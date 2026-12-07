"""Fixture store for Track C and query tests: a tiny graph covering all three schema layers.

Follows docs/design.md "Graph schema" and the Forecast contract in docs/plan.md §3. Pure Python
rows (`fixture_rows`) are written through named, MERGE-based queries: the business layer with
the real WP2 load queries (queries/load/), the forecast and cause layers with
queries/fixture/*.cypher. Every date is a Cypher DATE. All cause-layer data is simulated.

Contents:
- Products: 85123A, 22423 (statistical forecasts), 23300 (a launch, cold-start forecasts
  BASED_ON the other two). Weeks 2011-W27..2011-W35, SOLD actuals on every week for the old
  products and from the launch week for 23300; 2 customers with BOUGHT; 2 themes.
- Cycles 2011-W30 and 2011-W31 with base_value. Statistical forecasts for horizons 1-4
  (target = cycle + horizon weeks), REVISES between cycles for shared target weeks. Every
  statistical forecast has exactly one IN_CYCLE; cold-start forecasts have none (identity
  FOR + TARGETS + BASED_ON, `cycle` = launch week ISO id).
- DRIVEN_BY: top 5 drivers + OTHER per forecast; shap on the log scale with
  base_value + sum(shap) == log(value) exactly (OTHER is the residual of a chosen value).
- Drivers COMPUTED_FROM Sources (OTHER has no lineage); 2 injected Changes in cycle 2011-W31,
  with 3 MOVED {effect} edges (ADR-0023); 2 Planners (personas) with 3 Overrides.

Write it to disk for manual work (e.g. the MCP server):
    uv run python -m tests.fixtures.trail stores/tmp/track-c/fixture
"""

from __future__ import annotations

import math
import sys
import zlib
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import relate

from forecasttrail.graph import apply_schema, open_store, run_query, transaction

DIMS = 8  # tiny vectors; the vector index is created with this size
SKUS = {
    "85123A": ("WHITE HANGING HEART T-LIGHT HOLDER", 2.55, date(2009, 12, 1)),
    "22423": ("REGENCY CAKESTAND 3 TIER", 12.75, date(2009, 12, 1)),
    "23300": ("GARDENERS KNEELING PAD CUP OF TEA", 1.65, date(2011, 7, 18)),  # launch, W29
}
STATISTICAL = ("85123A", "22423")
LAUNCH = "23300"
WEEKS = [f"2011-W{n:02d}" for n in range(27, 36)]
CYCLES = {"2011-W30": 2.10, "2011-W31": 2.15}  # id -> base_value (log scale)
HORIZONS = (1, 2, 3, 4)
MOVED_EFFECT = -0.25  # (value - value_cf) / value of the price change on 85123A:2011-W31:2011-W32
COLD_HORIZONS = (1, 2)  # weeks since launch (contract: 1-8); horizon 1 = launch week
SOURCES = ("sales_history", "price_list", "product_graph", "calendar", "model")
DRIVER_SOURCES = {
    "lag_1": ["sales_history"],
    "lag_52": ["sales_history"],
    "rolling_4": ["sales_history"],
    "price": ["price_list"],
    "week_of_year": ["calendar"],
    "theme_momentum": ["product_graph", "sales_history"],
    "OTHER": [],
}
# Top-5 SHAP (log scale) per (sku, cycle); cycle 2011-W31 reflects the simulated price change
# on 85123A (price driver drops) and the sales revision on 22423 (lag_1 rises).
# 85123A, target 2011-W32, W30 -> W31 per-driver deltas are all distinct (no near-ties, so
# explain/change's top 3 is deterministic): price -0.45, lag_1 +0.08, rolling_4 -0.05,
# week_of_year +0.03, OTHER -0.02 (0.02*h residual, h 2 -> 1), theme_momentum +0.01.
TOP5: dict[tuple[str, str], dict[str, float]] = {
    ("85123A", "2011-W30"): {
        "lag_1": 0.60, "rolling_4": 0.45, "price": 0.10, "week_of_year": -0.20,
        "theme_momentum": 0.15,
    },
    ("85123A", "2011-W31"): {
        "lag_1": 0.68, "rolling_4": 0.40, "price": -0.35, "week_of_year": -0.17,
        "theme_momentum": 0.16,
    },
    ("22423", "2011-W30"): {
        "lag_1": 0.30, "rolling_4": 0.25, "lag_52": 0.12, "price": -0.40,
        "week_of_year": 0.05,
    },
    ("22423", "2011-W31"): {
        "lag_1": 0.55, "rolling_4": 0.28, "lag_52": 0.11, "price": -0.41,
        "week_of_year": 0.06,
    },
}  # fmt: skip


def week_start(iso: str) -> date:
    year, week = iso.split("-W")
    return date.fromisocalendar(int(year), int(week), 1)


def week_plus(iso: str, n: int) -> str:
    y, w, _ = (week_start(iso) + timedelta(weeks=n)).isocalendar()
    return f"{y}-W{w:02d}"


def forecast_id(sku: str, cycle: str, target_week: str) -> str:
    return f"{sku}:{cycle}:{target_week}"


def _embed(text: str) -> list[float]:
    out = [1e-3] * DIMS
    for word in text.split():
        out[zlib.crc32(word.encode()) % DIMS] += 1.0
    return out


def _qty(sku: str, iso: str) -> int:
    base = {"85123A": 9, "22423": 4, "23300": 3}[sku]
    return base + zlib.crc32(f"{sku}{iso}".encode()) % 5


def _forecast(sku: str, cycle: str, target: str, horizon: int, *, kind: str, value: float) -> dict:
    return {
        "id": forecast_id(sku, cycle, target),
        "sku": sku,
        "cycle": cycle,
        "target_week": target,
        "horizon": horizon,
        "kind": kind,
        "value": value,
        "p10": round(value * 0.7, 6),
        "p90": round(value * 1.3, 6),
    }


def fixture_rows() -> dict[str, list[dict[str, Any]]]:
    """Every row of the fixture graph, keyed by the query that loads it (pure, deterministic)."""
    products = [
        {
            "sku": sku,
            "description": desc,
            "price_band": 1 if price < 5 else 4,
            "launch_price": price,
            "first_sale": first,
            "curve_complete": first + timedelta(weeks=8),
            "is_launch": sku == LAUNCH,
        }
        for sku, (desc, price, first) in SKUS.items()
    ]
    launch_week = WEEKS[2]  # 2011-W29 = week of 23300's first_sale
    sold = [
        {
            "sku": sku,
            "week_iso": iso,
            "qty": _qty(sku, iso),
            "revenue": round(_qty(sku, iso) * SKUS[sku][1], 2),
            "price": SKUS[sku][1],
        }
        for sku in SKUS
        for iso in WEEKS
        if sku != LAUNCH or iso >= launch_week
    ]

    forecasts: list[dict[str, Any]] = []
    driven_by: list[dict[str, Any]] = []
    revises: list[dict[str, Any]] = []
    for (sku, cycle), top in TOP5.items():
        base = CYCLES[cycle]
        for h in HORIZONS:
            target = week_plus(cycle, h)
            value = round(math.exp(base + sum(top.values()) + 0.02 * h), 6)
            f = _forecast(sku, cycle, target, h, kind="statistical", value=value)
            forecasts.append(f)
            other = math.log(value) - base - sum(top.values())  # exact residual
            ranked = sorted(top.items(), key=lambda kv: -abs(kv[1]))
            for rank, (driver, shap) in enumerate(ranked, start=1):
                driven_by.append(
                    {"id": f["id"], "driver": driver, "shap": shap, "rank": rank,
                     "feature_value": float(_qty(sku, week_plus(cycle, -1)))}
                )  # fmt: skip
            driven_by.append(
                {"id": f["id"], "driver": "OTHER", "shap": other, "rank": len(top) + 1,
                 "feature_value": None}
            )  # fmt: skip
    by_id = {f["id"]: f for f in forecasts}
    for f in forecasts:
        if f["cycle"] != "2011-W31":
            continue
        prev = by_id.get(forecast_id(f["sku"], "2011-W30", f["target_week"]))
        if prev is not None:
            revises.append(
                {"id": f["id"], "previous_id": prev["id"], "delta": f["value"] - prev["value"]}
            )

    based_on = []
    for h in COLD_HORIZONS:
        target = week_plus(launch_week, h - 1)
        f = _forecast(LAUNCH, launch_week, target, h, kind="cold_start", value=3.0 + h)
        forecasts.append(f)
        for rank, (analog, weight) in enumerate((("85123A", 0.6), ("22423", 0.4)), start=1):
            based_on.append(
                {"id": f["id"], "analog": analog, "weight": weight, "method": "day0", "rank": rank}
            )

    w32 = "2011-W32"
    return {
        "load/products": products,
        "load/product_embeddings": [{"sku": p["sku"], "emb": _embed(p["description"])}
                                    for p in products],
        "load/themes": [{"name": "HEART", "keywords": ["HEART"]}, {"name": "TEA", "keywords": ["TEA"]}],
        "load/has_theme": [{"sku": "85123A", "theme": "HEART"}, {"sku": "23300", "theme": "TEA"}],
        "load/weeks": [{"iso": iso, "start": week_start(iso)} for iso in WEEKS],
        "load/customers": [{"id": "12346", "country": "United Kingdom"},
                           {"id": "12347", "country": "Iceland"}],
        "load/sold": sold,
        "load/bought": [
            {"customer_id": "12346", "sku": "85123A", "first_week": "2009-W49", "qty": 30, "n_orders": 3},
            {"customer_id": "12346", "sku": "23300", "first_week": launch_week, "qty": 6, "n_orders": 1},
            {"customer_id": "12347", "sku": "22423", "first_week": "2010-W10", "qty": 4, "n_orders": 2},
        ],
        "fixture/cycles": [
            {"id": c, "as_of": week_start(c) - timedelta(days=1), "model_version": "fixture-1",
             "base_value": b}
            for c, b in CYCLES.items()
        ],
        "fixture/sources": [{"name": s} for s in SOURCES],
        "fixture/drivers": [{"name": d, "sources": s} for d, s in DRIVER_SOURCES.items()],
        "fixture/forecasts": forecasts,
        "fixture/in_cycle": [{"id": f["id"]} for f in forecasts if f["kind"] == "statistical"],
        "fixture/revises": revises,
        "fixture/driven_by": driven_by,
        "fixture/based_on": based_on,
        "fixture/changes": [
            {"id": "chg-2011-W31-price-85123A", "kind": "price_change", "cycle": "2011-W31",
             "description": "Simulated: list price of 85123A raised 10%", "injected": True,
             "source": "price_list", "skus": ["85123A"]},
            {"id": "chg-2011-W31-rev-22423", "kind": "data_revision", "cycle": "2011-W31",
             "description": "Simulated: week 2011-W29 sales of 22423 revised up 40%",
             "injected": True, "source": "sales_history", "skus": ["22423"]},
        ],
        # ADR-0023 evidence (simulated): the price change moved 85123A's W31 forecasts of W32
        # and W33 (not W34/W35: no edge = no measurable effect); the revision moved 22423's W32.
        "load/moved": [
            {"id": "chg-2011-W31-price-85123A", "forecast": forecast_id("85123A", "2011-W31", w32),
             "effect": MOVED_EFFECT},
            {"id": "chg-2011-W31-price-85123A",
             "forecast": forecast_id("85123A", "2011-W31", "2011-W33"), "effect": -0.1},
            {"id": "chg-2011-W31-rev-22423", "forecast": forecast_id("22423", "2011-W31", w32),
             "effect": 0.2},
        ],
        "fixture/planners": [
            {"name": "Olivia", "persona": "optimist (simulated)"},
            {"name": "Sam", "persona": "sandbagger (simulated)"},
        ],
        "fixture/overrides": [
            {"id": "ovr-1", "planner": "Olivia", "forecast_id": forecast_id("85123A", "2011-W31", w32),
             "delta_pct": 0.20, "reason": "promo expected", "cycle": "2011-W31"},
            {"id": "ovr-2", "planner": "Olivia", "forecast_id": forecast_id("22423", "2011-W30", w32),
             "delta_pct": 0.15, "reason": "promo expected", "cycle": "2011-W30"},
            {"id": "ovr-3", "planner": "Sam", "forecast_id": forecast_id("22423", "2011-W31", w32),
             "delta_pct": -0.25, "reason": "stock risk", "cycle": "2011-W31"},
        ],
    }  # fmt: skip


def load_fixture(conn: relate.Connection) -> dict[str, int]:
    """Apply the schema (DIMS-d vectors) and load every fixture row, one transaction per query.

    Idempotent (MERGE on keys). Returns rows per query.
    """
    apply_schema(conn, dims=DIMS)
    counts = {}
    for query, rows in fixture_rows().items():
        with transaction(conn) as tx:
            run_query(tx, query, {"rows": rows, "dims": DIMS})
        counts[query] = len(rows)
    return counts


def write_fixture_store(path: Path | str) -> Path:
    """Write the fixture graph to a directory store or `.rl` file at `path` (created if absent)."""
    target = Path(path)
    conn = open_store(target)
    try:
        load_fixture(conn)
    finally:
        conn.close()
    return target


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m tests.fixtures.trail <store path>")
    print(f"fixture store written to {write_fixture_store(sys.argv[1])}")
