"""Two-writer workload for tests/test_two_writers.py (simulated data, test only).

Seeds the fixture store with N synthetic products (TW0000..), N synthetic planners (TP0000..),
cycle 2011-W32 and one 2011-W31 statistical forecast per product, all labelled simulated.
Then two processes write through `relate serve` at the same time:

- cycle runner: per transaction, the product's new 2011-W32 forecast (FOR, TARGETS, IN_CYCLE,
  REVISES -> its 2011-W31 forecast); every 10th transaction also a cold-start forecast with
  BASED_ON and no IN_CYCLE;
- override agent: per transaction, agent/record_override for planner TP<i> on product TW<i>,
  week 2011-W33 (the latest-cycle forecast: W31 or W32 depending on the race).

Both iterate products in the same order, so they touch the same Forecast nodes. With --hot
both also bump one shared WriterRun counter per transaction (agent/writers_progress), which
forces write-write conflicts (the 4 Dec spike's worst case).

    python -m tests.two_writer_workload --role cycle|override --n N --uri bolt://... --start-at T
prints one JSON line: committed, abandoned, retries, gave_up, ids.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from forecasttrail.agent.bolt import Statement, connect_bolt, run_writes
from forecasttrail.graph import open_store, run_query, transaction
from tests.fixtures.trail import write_fixture_store

NEW_CYCLE, PREV_CYCLE, TARGET, LAUNCH_WEEK = "2011-W32", "2011-W31", "2011-W33", "2011-W29"
REASON = "two-writer test (simulated)"


def sku(i: int) -> str:
    return f"TW{i:04d}"


def planner(i: int) -> str:
    return f"TP{i:04d}"


def _forecast(i: int, cycle: str, target: str, horizon: int, kind: str, value: float) -> dict:  # noqa: PLR0917
    s = sku(i)
    return {
        "id": f"{s}:{cycle}:{target}",
        "sku": s,
        "cycle": cycle,
        "target_week": target,
        "horizon": horizon,
        "kind": kind,
        "value": value,
        "p10": value * 0.7,
        "p90": value * 1.3,
    }


def seed(path: Path, n: int) -> Path:
    write_fixture_store(path)
    first = date(2010, 1, 4)
    products = [
        {
            "sku": sku(i),
            "description": f"TWO WRITER TEST ITEM {i}",
            "price_band": 1,
            "launch_price": 1.0,
            "first_sale": first,
            "curve_complete": first + timedelta(weeks=8),
            "is_launch": False,
        }
        for i in range(n)
    ]
    prev = [_forecast(i, PREV_CYCLE, TARGET, 2, "statistical", 10.0) for i in range(n)]
    loads: list[tuple[str, list[dict[str, Any]]]] = [
        ("load/products", products),
        ("fixture/planners", [{"name": planner(i), "persona": REASON} for i in range(n)]),
        (
            "fixture/cycles",
            [
                {
                    "id": NEW_CYCLE,
                    "as_of": date(2011, 8, 7),
                    "model_version": "fixture-1",
                    "base_value": 2.2,
                }
            ],
        ),
        ("fixture/forecasts", prev),
        ("fixture/in_cycle", [{"id": f["id"]} for f in prev]),
    ]
    conn = open_store(path)
    try:
        for name, rows in loads:
            with transaction(conn) as tx:
                run_query(tx, name, {"rows": rows})
    finally:
        conn.close()
    return path


def cycle_batches(n: int) -> list[list[Statement]]:
    out = []
    for i in range(n):
        new = _forecast(i, NEW_CYCLE, TARGET, 1, "statistical", 11.0)
        prev_id = f"{sku(i)}:{PREV_CYCLE}:{TARGET}"
        batch: list[Statement] = [
            ("fixture/forecasts", {"rows": [new]}),
            ("fixture/in_cycle", {"rows": [{"id": new["id"]}]}),
            (
                "fixture/revises",
                {"rows": [{"id": new["id"], "previous_id": prev_id, "delta": 1.0}]},
            ),
        ]
        if i % 10 == 0:
            cold = _forecast(i, LAUNCH_WEEK, LAUNCH_WEEK, 1, "cold_start", 3.0)
            batch += [
                ("fixture/forecasts", {"rows": [cold]}),
                (
                    "fixture/based_on",
                    {
                        "rows": [
                            {
                                "id": cold["id"],
                                "analog": "85123A",
                                "weight": 1.0,
                                "method": "day0",
                                "rank": 1,
                            }
                        ]
                    },
                ),
            ]
        out.append(batch)
    return out


def override_batches(n: int) -> list[list[Statement]]:
    return [
        [
            (
                "agent/record_override",
                {
                    "sku": sku(i),
                    "target_week": TARGET,
                    "planner": planner(i),
                    "delta_pct": 0.1,
                    "reason": REASON,
                },
            )
        ]
        for i in range(n)
    ]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--role", choices=["cycle", "override"], required=True)
    p.add_argument("--n", type=int, required=True)
    p.add_argument("--uri", required=True)
    p.add_argument("--start-at", type=float, default=0.0)
    p.add_argument("--hot", default="", help="WriterRun id both writers bump in every tx")
    args = p.parse_args(argv)
    batches = cycle_batches(args.n) if args.role == "cycle" else override_batches(args.n)
    if args.hot:
        batches = [[*b, ("agent/writers_progress", {"run": args.hot})] for b in batches]
    driver = connect_bolt(args.uri)
    try:
        driver.verify_connectivity()
        time.sleep(max(0.0, args.start_at - time.time()))  # start both writers together
        report = run_writes(driver, batches)
    finally:
        driver.close()
    # record_override returns the Override id; the cycle runner's loads return no rows
    ids = (
        [b[0][0]["override_id"] for b in report.results if b[0]] if args.role == "override" else []
    )
    print(json.dumps({"role": args.role, **report.as_dict(), "ids": ids}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
