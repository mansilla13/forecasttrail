"""`ft writers` (`make writers`): two writers share one store through `relate serve`. No LLM.

ADR-0001 / design doc "Concurrent writers": a store has one embedded writer at most, so the
cycle runner and the override writer both write over Bolt (neo4j driver), in explicit
transactions under graph.with_retry, while `relate serve` owns the store.

1. Plan (read-only on the source store, before anything is written): the next planning cycle
   after the latest one in the store, computed by the real cycle runner code (features as known
   at its as_of, the SIMULATED change plan applied, LightGBM, SHAP top-k + OTHER, REVISES to
   the latest cycle), and the SIMULATED planner personas' overrides of that new cycle
   (sim.persona_overrides, the same rules as the simulation step).
2. Copy the source store to settings [writers] scratch_store (wiped first). The source store is
   never written, so its clean-build record stays valid (ADR-0019).
3. `relate serve` on the copy; two processes start together:
   - cycle runner: the Cycle node, then whole SKUs per transaction (forecasts + IN_CYCLE,
     DRIVEN_BY, REVISES), with load/* queries;
   - override writer (scripted, simulated personas, no LLM): one agent/record_override per
     transaction (the tool the LLM override agent calls), paced over the cycle write. Each
     override lands on the current forecast at commit time: the new cycle's forecast once the
     cycle runner has written it, else the previous cycle's (ADR-0013, WP7b).
4. Invariants over Bolt (queries/agent/check_*): unique Forecast ids, statistical forecasts with
   exactly one IN_CYCLE, cold-start forecasts with none, every Override with one ADJUSTS and one
   MADE, the new cycle complete with at most one REVISES per forecast; no abandoned
   transaction. Exit 1 when one fails.

    python -m forecasttrail.agent.writers --role cycle|override --plan F --uri U --start-at T
runs one writer (the parent starts two); prints one JSON report line.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any

import pandas as pd
import relate
import typer

from forecasttrail.agent.bolt import Statement, connect_bolt, read_query, run_writes
from forecasttrail.agent.serve import ServeError, serve_store
from forecasttrail.config import ROOT, ProjectConfig, get_config
from forecasttrail.forecast.calendar import (
    Cycle,
    model_version,
    planning_cycles,
    week_monday,
    week_plus,
)
from forecasttrail.forecast.cycles import (
    cycle_features,
    driven_by_rows,
    forecast_rows,
    revises_rows,
    split_weekly,
)
from forecasttrail.forecast.model import forecast
from forecasttrail.graph import run_query
from forecasttrail.ingest.pipeline import output_paths
from forecasttrail.sim import (
    apply_changes,
    christmas_lines,
    model_for_cycle,
    persona_overrides,
    plan_changes,
    stockout_drops,
)

Batch = list[Statement]


class WritersError(RuntimeError):
    """The demo cannot run (no source store, no cycles, scratch path not allowed)."""


# ---------------------------------------------------------------- 1. plan (read-only)


@dataclass
class WritersPlan:
    cycle: str  # the new cycle the cycle runner writes
    previous_cycle: str
    model_version: str
    cycle_batches: list[Batch]
    override_batches: list[Batch]

    def to_json(self) -> str:
        return json.dumps(self.__dict__, default=str)

    @classmethod
    def from_json(cls, text: str) -> WritersPlan:
        doc = json.loads(text)
        doc["cycle_batches"] = [[(n, p) for n, p in b] for b in doc["cycle_batches"]]
        doc["override_batches"] = [[(n, p) for n, p in b] for b in doc["override_batches"]]
        return cls(**doc)


def _plain(v: Any) -> Any:
    """JSON/Bolt-safe scalars (numpy -> Python; NaN -> None)."""
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: _plain(v) for k, v in r.items()} for r in rows]


def persona_frame(  # noqa: PLR0917 - the persona inputs, as sim.step.persona_inputs
    conn: relate.Connection,
    forecasts: list[dict[str, Any]],
    sales: pd.DataFrame,
    prices: pd.DataFrame,
    changes: pd.DataFrame,
    skus: list[str],
    cfg: ProjectConfig,
) -> pd.DataFrame:
    """The new cycle's forecasts with the persona inputs (as sim.step.persona_inputs builds
    them for the stored cycles): christmas_line, drop_prior, actual."""
    sim = cfg.simulation
    fc = pd.DataFrame(forecasts)
    cycle = str(fc["cycle"].iloc[0])
    themed = [
        r["sku"]
        for r in run_query(conn, "sim/theme_skus", {"theme": sim.christmas_theme, "skus": skus})
    ]
    first = planning_cycles(cfg.cycles, cfg.model)[0]
    lines = christmas_lines(
        sales,
        skus,
        themed,
        first.as_of.year - 1,
        cfg.model.christmas_weeks,
        sim.christmas_line_ratio,
    )
    fc["christmas_line"] = fc["sku"].isin(sorted(lines))
    known, _ = apply_changes(sales, prices, changes, cycle)
    drops = stockout_drops(known, skus, cycle, sim).to_dict()
    fc["drop_prior"] = [float(drops.get(s, math.nan)) for s in fc["sku"]]
    qty = sales.assign(week=pd.to_datetime(sales["week_start"]).dt.date)
    by_week: dict[tuple[str, Any], float] = {
        (str(k[0]), k[1]): float(v)  # type: ignore[index]
        for k, v in qty.groupby(["sku", "week"])["qty"].sum().items()
    }
    fc["actual"] = [
        by_week.get((s, week_monday(w)), 0.0)
        for s, w in zip(fc["sku"], fc["target_week"], strict=True)
    ]
    return fc


def plan_writes(conn: relate.Connection, cfg: ProjectConfig) -> WritersPlan:
    """The next cycle and the simulated overrides of it, from a read-only connection."""
    cycles = [r["cycle"] for r in run_query(conn, "agent/list_cycles")]
    if not cycles:
        raise WritersError("the source store has no planning cycles (run `make build`)")
    previous = cycles[-1]
    paths = output_paths(cfg.paths.processed_dir)
    sales, prices = split_weekly(pd.read_parquet(paths["weekly_sales"]))
    skus = sorted(pd.read_parquet(paths["forecast_set"])["sku"].astype(str).tolist())
    planned = [c.id for c in planning_cycles(cfg.cycles, cfg.model)]
    changes = plan_changes(skus, planned, cfg.simulation, sales=sales)

    new_id = week_plus(previous, 1)
    model = model_for_cycle(cfg.model, changes, new_id, cfg.simulation)
    cycle = Cycle(new_id, week_monday(new_id) - timedelta(days=1), model_version(model))
    run_cfg = cfg.model_copy(update={"model": model})
    feats = cycle_features(conn, cycle, sales, prices, skus=skus, cfg=run_cfg, changes=changes)
    fc = forecast(feats, model)
    rows = _rows(forecast_rows(cycle, fc))
    drivers = [_rows(g) for g in driven_by_rows(rows, fc, model.shap_top_k)]
    latest = run_query(conn, "agent/latest_forecasts", {"planner": ""})
    prev = {
        (r["sku"], r["target_week"]): (f"{r['sku']}:{r['cycle']}:{r['target_week']}", r["value"])
        for r in latest
    }
    revises = {r["id"]: r for r in _rows(revises_rows(rows, prev))}

    cycle_row = {
        "id": cycle.id,
        "as_of": cycle.as_of.isoformat(),
        "model_version": cycle.model_version,
        "base_value": _plain(fc.base_value),
    }
    batches: list[Batch] = [[("load/cycles", {"rows": [cycle_row]})]]
    by_sku: dict[str, list[int]] = {}
    for i, r in enumerate(rows):
        by_sku.setdefault(r["sku"], []).append(i)
    order = sorted(by_sku)
    step = cfg.writers.skus_per_tx
    for k in range(0, len(order), step):
        idx = [i for s in order[k : k + step] for i in by_sku[s]]
        f_rows = [rows[i] for i in idx]
        batches.append(
            [
                ("load/forecasts", {"rows": f_rows}),
                ("load/driven_by", {"rows": [d for i in idx for d in drivers[i]]}),
                (
                    "load/revises",
                    {"rows": [revises[f["id"]] for f in f_rows if f["id"] in revises]},
                ),
            ]
        )

    frame = persona_frame(conn, rows, sales, prices, changes, skus, cfg)
    overrides = persona_overrides(frame, new_id, cfg.simulation).sort_values("id")
    override_batches: list[Batch] = [
        [
            (
                "agent/record_override",
                {
                    "sku": o["sku"],
                    "target_week": o["target_week"],
                    "planner": o["planner"],
                    "delta_pct": float(o["delta_pct"]),
                    "reason": o["reason"],
                },
            )
        ]
        for o in overrides.to_dict("records")
    ]
    return WritersPlan(new_id, previous, cycle.model_version, batches, override_batches)


# ---------------------------------------------------------------- 3. one writer process


def run_role(role: str, plan: WritersPlan, uri: str, start_at: float, pause_s: float) -> dict:
    batches = plan.cycle_batches if role == "cycle" else plan.override_batches
    driver = connect_bolt(uri)
    try:
        driver.verify_connectivity()
        time.sleep(max(0.0, start_at - time.time()))  # start both writers together
        t0 = time.perf_counter()
        if role == "cycle":
            report = run_writes(driver, batches)
        else:  # paced: one override per transaction, spread over the cycle write
            report = run_writes(driver, _paced(batches, pause_s))
        seconds = time.perf_counter() - t0
    finally:
        driver.close()
    out = {"role": role, **report.as_dict(), "seconds": round(seconds, 2)}
    if role == "override":  # where each record_override landed (None: no open forecast)
        out["landed"] = [rows[0][0] if rows and rows[0] else None for rows in report.results]
    return out


def _paced(batches: list[Batch], pause_s: float):
    for i, b in enumerate(batches):
        if i:
            time.sleep(pause_s)
        yield b


# ---------------------------------------------------------------- 2 + 4. orchestration


@dataclass
class WritersResult:
    plan: WritersPlan
    reports: dict[str, dict[str, Any]]
    checks: dict[str, Any]
    failures: list[str] = field(default_factory=list)
    scratch: Path = Path()

    @property
    def ok(self) -> bool:
        return not self.failures


def scratch_path(cfg: ProjectConfig) -> Path:
    path = cfg.writers.scratch_store
    path = path if path.is_absolute() else ROOT / path
    tmp = cfg.paths.tmp_stores
    if tmp not in path.parents:
        raise WritersError(f"[writers] scratch_store must be under {tmp} (it is wiped): {path}")
    return path


def copy_store(source: Path, scratch: Path) -> None:
    if scratch.resolve() == source.resolve():
        raise WritersError("the scratch store must not be the source store")
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, scratch)


def check_invariants(driver: Any, plan: WritersPlan) -> tuple[dict[str, Any], list[str]]:
    ids = read_query(driver, "agent/check_forecast_ids")[0]
    in_cycle = read_query(driver, "agent/check_in_cycle")[0]
    cold = read_query(driver, "agent/check_cold_start")[0]
    ovr = read_query(driver, "agent/check_overrides")[0]
    new = read_query(driver, "agent/check_cycle", {"cycle": plan.cycle})[0]
    expected = sum(len(b[0][1]["rows"]) for b in plan.cycle_batches[1:])
    checks = {
        "forecasts": ids["forecasts"],
        "duplicate_forecast_ids": ids["forecasts"] - ids["ids"],
        "statistical_without_one_in_cycle": in_cycle["bad"],
        "cold_start_forecasts": cold["forecasts"],
        "cold_start_with_in_cycle": cold["bad"],
        "overrides": ovr["overrides"],
        "overrides_without_one_adjusts_and_made": ovr["bad"],
        "new_cycle_forecasts": new["forecasts"],
        "new_cycle_expected": expected,
        "new_cycle_revises": new["revises"],
        "new_forecasts_with_2plus_revises": new["bad"],
    }
    failures = [
        f"{k} = {checks[k]}"
        for k in (
            "duplicate_forecast_ids",
            "statistical_without_one_in_cycle",
            "cold_start_with_in_cycle",
            "overrides_without_one_adjusts_and_made",
            "new_forecasts_with_2plus_revises",
        )
        if checks[k]
    ]
    if new["forecasts"] != expected:
        failures.append(f"new cycle has {new['forecasts']} forecasts, expected {expected}")
    return checks, failures


def run_demo(source: Path, cfg: ProjectConfig, log=print) -> WritersResult:
    """Plan, copy, serve, run both writers at once, check the invariants."""
    if not source.is_dir():
        raise WritersError(f"source store not found (a directory store is needed): {source}")
    scratch = scratch_path(cfg)
    log(f"1/4 planning the next cycle and the simulated overrides (read-only on {source})")
    conn = relate_connect(source)
    try:
        plan = plan_writes(conn, cfg)
    finally:
        conn.close()
    n_fc = sum(len(b[0][1]["rows"]) for b in plan.cycle_batches[1:])
    log(
        f"    cycle runner: cycle {plan.cycle} ({plan.model_version}), {n_fc} forecasts in "
        f"{len(plan.cycle_batches)} transactions; override writer: "
        f"{len(plan.override_batches)} simulated persona overrides"
    )
    log(f"2/4 copying the store to {scratch} (the source is never written)")
    copy_store(source, scratch)
    plan_file = scratch.parent / f"{scratch.name}.plan.json"
    plan_file.write_text(plan.to_json(), encoding="utf-8")
    log("3/4 relate serve on the copy; both writers start together over Bolt")
    w = cfg.writers
    with serve_store(
        scratch, scratch.parent / f"{scratch.name}.serve.log", ready_timeout_s=w.ready_timeout_s
    ) as served:
        env = {**os.environ, "FT_BOLT_TOKEN": served.token}
        start_at = time.time() + 2.0
        procs = {
            role: subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "forecasttrail.agent.writers",
                    "--role",
                    role,
                    "--plan",
                    str(plan_file),
                    "--uri",
                    served.uri,
                    "--start-at",
                    str(start_at),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                cwd=ROOT,
            )
            for role in ("cycle", "override")
        }
        reports: dict[str, dict[str, Any]] = {}
        failures: list[str] = []
        for role, p in procs.items():
            out, err = p.communicate(timeout=w.writer_timeout_s)
            if p.returncode != 0:
                failures.append(f"{role} writer exited {p.returncode}: {err.strip()[-500:]}")
                continue
            reports[role] = json.loads(out.strip().splitlines()[-1])
        log("4/4 checking the graph invariants over Bolt")
        with connect_bolt(served.uri, served.auth) as driver:
            checks, broken = check_invariants(driver, plan)
    failures += broken
    for role, r in reports.items():
        if r["abandoned"] or r["gave_up"]:
            failures.append(f"{role} writer abandoned {r['abandoned']} transaction(s)")
    return WritersResult(plan, reports, checks, failures, scratch)


def relate_connect(path: Path) -> relate.Connection:
    from forecasttrail.graph import open_store  # noqa: PLC0415

    return open_store(path, read_only=True)


def landed_counts(result: WritersResult) -> dict[str, int]:
    """Where the override writer's overrides landed: new cycle, previous cycle, or nowhere
    (no open forecast for the week at commit time)."""
    out = {"new_cycle": 0, "previous_cycle": 0, "no_open_forecast": 0}
    for row in result.reports.get("override", {}).get("landed", []):
        if row is None:
            out["no_open_forecast"] += 1
        elif row["cycle"] == result.plan.cycle:
            out["new_cycle"] += 1
        else:
            out["previous_cycle"] += 1
    return out


def writers(
    source: Annotated[
        Path | None,
        typer.Option(help="Directory store to copy (default: the working store, FT_STORE)"),
    ] = None,
) -> None:
    """Two writers at once through `relate serve` on a scratch copy (no LLM, no key)."""
    from rich.console import Console  # noqa: PLC0415
    from rich.table import Table  # noqa: PLC0415

    console = Console()
    cfg = get_config()
    try:
        result = run_demo(source or cfg.paths.working_store, cfg, log=console.print)
    except (WritersError, ServeError) as err:
        console.print(f"[red]{err}[/]")
        raise typer.Exit(1) from err
    t = Table(title="Two writers through relate serve (Bolt)")
    for col in ("writer", "committed", "conflicts retried", "abandoned", "seconds"):
        t.add_column(col, justify="left" if col == "writer" else "right")
    names = {"cycle": "cycle runner", "override": "override writer (simulated personas)"}
    for role, r in result.reports.items():
        t.add_row(names[role], str(r["committed"]), str(r["retries"]), str(r["abandoned"]),
                  f"{r['seconds']:.1f}")  # fmt: skip
    console.print(t)
    landed = landed_counts(result)
    console.print(
        f"Simulated overrides landed on: new cycle {result.plan.cycle} {landed['new_cycle']}, "
        f"previous cycle {result.plan.previous_cycle} {landed['previous_cycle']} (its forecast "
        f"was current at commit time), no open forecast {landed['no_open_forecast']}"
    )
    inv = Table(title="Invariants after both writers finished")
    inv.add_column("check")
    inv.add_column("value", justify="right")
    for k, v in result.checks.items():
        inv.add_row(k, str(v))
    console.print(inv)
    console.print(f"Scratch store (kept for inspection, wiped on the next run): {result.scratch}")
    if not result.ok:
        for f in result.failures:
            console.print(f"[red]FAIL: {f}[/]")
        raise typer.Exit(1)
    console.print("[green]PASS: every invariant holds and no transaction was abandoned[/]")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="forecasttrail.agent.writers")
    p.add_argument("--role", choices=["cycle", "override"], required=True)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--uri", required=True)
    p.add_argument("--start-at", type=float, default=0.0)
    args = p.parse_args(argv)
    plan = WritersPlan.from_json(args.plan.read_text(encoding="utf-8"))
    pause = get_config().writers.override_pause_s
    print(json.dumps(run_role(args.role, plan, args.uri, args.start_at, pause), default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
