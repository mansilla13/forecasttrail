"""`ft build --step simulation` (WP4): SIMULATED changes and planner overrides into the graph.

Runs after `cycles`, which already applied the same (deterministic) change plan to its inputs.
Writes Change (injected = true) -[:IN_SOURCE]-> Source, -[:AFFECTS]-> Product,
-[:ALTERS {delta}]-> Week (ADR-0022, the input weeks it altered) and -[:MOVED {effect}]->
Forecast (ADR-0023, its nonzero counterfactual effects, `sim.moved`), Planner
(persona) -[:MADE]-> Override -[:ADJUSTS]-> Forecast, and data/ground_truth/{changes,overrides}.csv.
Simulated nodes are deleted and rewritten on every run (queries/sim/clear_*), all other writes
MERGE on unique ids, so a re-run with the same seed gives an identical graph and CSVs.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import relate
from rich.table import Table

from forecasttrail.config import ProjectConfig
from forecasttrail.forecast.calendar import planning_cycles
from forecasttrail.forecast.cycles import split_weekly
from forecasttrail.graph import RetryStats, run_query, transaction, with_retry
from forecasttrail.graph.build import load_rows
from forecasttrail.ingest.pipeline import output_paths
from forecasttrail.sim import (
    apply_changes,
    change_sources,
    christmas_lines,
    informed_candidates,
    override_fva,
    persona_overrides,
    plan_changes,
    planners,
    stockout_drops,
)
from forecasttrail.sim.lineage import change_alters
from forecasttrail.sim.moved import write_moved
from forecasttrail.steps import BuildContext, build_step

CHANGES_CSV = "changes.csv"
OVERRIDES_CSV = "overrides.csv"


@dataclass(frozen=True)
class SimResult:
    changes: pd.DataFrame
    overrides: pd.DataFrame
    planners: pd.DataFrame
    fva: pd.DataFrame  # sim.override_fva (missing SOLD = 0 units)
    informed_candidates: int  # forecasts qualifying for informed_planner (all cycles)
    seconds: float


def _clear(conn: relate.Connection, query: str, stats: RetryStats) -> None:
    def work() -> None:
        with transaction(conn) as tx:
            run_query(tx, query)

    with_retry(work, stats=stats)


def change_rows(changes: pd.DataFrame) -> list[dict[str, Any]]:
    out = []
    for r, source in zip(changes.to_dict("records"), change_sources(changes), strict=True):
        mag = r["magnitude"]
        out.append(
            {
                "id": str(r["id"]),
                "kind": str(r["kind"]),
                "cycle": str(r["cycle"]),
                "sku": str(r["sku"]) or None,
                "magnitude": None if mag is None or pd.isna(mag) else float(mag),
                "description": str(r["description"]),
                "source": source,
                "injected": True,  # every planned change is simulated (sim/clear_changes)
            }
        )
    return out


def affects_rows(changes: pd.DataFrame, skus: list[str]) -> list[dict[str, Any]]:
    """A data or price change AFFECTS its SKU; a model_bump AFFECTS every forecast-set SKU
    (WP5's explain/change matches a Change to a forecast through AFFECTS; ADR-0008)."""
    out = []
    for cid, kind, sku in zip(changes["id"], changes["kind"], changes["sku"], strict=True):
        targets = skus if kind == "model_bump" else [str(sku)]
        out.extend({"id": str(cid), "sku": s} for s in targets)
    return out


def alters_rows(alters: pd.DataFrame) -> list[dict[str, Any]]:
    """load/change_alters rows (id, week, delta) from sim.lineage.change_alters (ADR-0022)."""
    return [
        {"id": str(i), "week": str(w), "delta": float(d)}
        for i, w, d in zip(alters["id"], alters["week"], alters["delta"], strict=True)
    ]


def persona_inputs(  # noqa: PLR0917
    conn: relate.Connection,
    sales: pd.DataFrame,
    prices: pd.DataFrame,
    changes: pd.DataFrame,
    skus: list[str],
    cfg: ProjectConfig,
) -> pd.DataFrame:
    """Statistical forecasts from the graph (with actual: target-week units, 0 without SOLD)
    + christmas_line and drop_prior (as known at the
    forecast's cycle, with the cycle's simulated changes applied)."""
    sim = cfg.simulation
    fc = pd.DataFrame(run_query(conn, "sim/statistical_forecasts"))
    if fc.empty:
        raise ValueError("no statistical forecasts in the store (run `ft build --step cycles`)")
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
    drop = np.full(len(fc), np.nan)
    for cycle in sorted(fc["cycle"].unique()):
        known, _ = apply_changes(sales, prices, changes, str(cycle))
        prior = stockout_drops(known, skus, str(cycle), sim)
        mask = (fc["cycle"] == cycle).to_numpy()
        drop[mask] = fc.loc[mask, "sku"].map(prior).to_numpy(dtype=float)
    fc["drop_prior"] = drop
    return fc


def run_simulation(  # noqa: PLR0917
    conn: relate.Connection,
    sales: pd.DataFrame,
    prices: pd.DataFrame,
    skus: list[str],
    cfg: ProjectConfig,
    out_dir: Path,
    stats: RetryStats | None = None,
) -> SimResult:
    """Plan (same plan as the cycles step), write changes, planners and overrides, write CSVs."""
    stats = stats if stats is not None else RetryStats()
    t0 = time.perf_counter()
    size = cfg.build.batch_size
    sim = cfg.simulation
    cycle_ids = [c.id for c in planning_cycles(cfg.cycles, cfg.model)]
    changes = plan_changes(skus, cycle_ids, sim, sales=sales)

    _clear(conn, "sim/clear_changes", stats)
    _clear(conn, "sim/clear_overrides", stats)
    load_rows(conn, "load/changes", change_rows(changes), batch_size=size, stats=stats)
    load_rows(
        conn, "load/change_affects", affects_rows(changes, skus), batch_size=size, stats=stats
    )
    alters = change_alters(sales, prices, changes, cycle_ids[-1], skus)
    load_rows(conn, "load/change_alters", alters_rows(alters), batch_size=size, stats=stats)

    people = pd.DataFrame(
        [{"name": p.name, "persona": p.persona, "reason": p.reason} for p in planners(sim)]
    )
    rows = [{"name": p.name, "persona": p.persona, "simulated": True} for p in planners(sim)]
    load_rows(conn, "load/planners", rows, batch_size=size, stats=stats)

    fc = persona_inputs(conn, sales, prices, changes, skus, cfg)
    parts = [persona_overrides(fc, c, sim) for c in cycle_ids]
    overrides = pd.concat(parts, ignore_index=True).sort_values("id", ignore_index=True)
    ovr_rows = [
        {k: r[k] for k in ("id", "planner", "forecast_id", "delta_pct", "reason", "cycle")}
        | {"simulated": True}
        for r in overrides.to_dict("records")
    ]
    load_rows(conn, "load/overrides", ovr_rows, batch_size=size, stats=stats)

    out_dir.mkdir(parents=True, exist_ok=True)
    changes.to_csv(out_dir / CHANGES_CSV, index=False, lineterminator="\n")
    overrides.to_csv(out_dir / OVERRIDES_CSV, index=False, lineterminator="\n")
    fva = override_fva(overrides, fc)
    n_informed = informed_candidates(fc, sim)
    return SimResult(changes, overrides, people, fva, n_informed, time.perf_counter() - t0)


def read_changes_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, keep_default_na=False, na_values={"magnitude": [""]})


@dataclass(frozen=True)
class SimCheck:
    missing_in_graph: list[str]
    missing_in_csv: list[str]
    not_injected: int
    bad_edges: int  # changes without exactly one IN_SOURCE or without AFFECTS
    bad_overrides: int  # overrides without exactly one planner and one forecast
    unlabeled_planners: int

    @property
    def ok(self) -> bool:
        return not (
            self.missing_in_graph
            or self.missing_in_csv
            or self.not_injected
            or self.bad_edges
            or self.bad_overrides
            or self.unlabeled_planners
        )


def check_simulation(conn: relate.Connection, out_dir: Path) -> SimCheck:
    """Every injected change is in the graph and in changes.csv (and vice versa); every
    simulated node is labeled and correctly linked."""
    graph = run_query(conn, "sim/changes")
    csv_ids = set(read_changes_csv(out_dir / CHANGES_CSV)["id"].astype(str))
    injected = {r["id"] for r in graph if r["injected"] is True}
    ovr = run_query(conn, "sim/overrides")
    people = run_query(conn, "sim/planners")
    return SimCheck(
        missing_in_graph=sorted(csv_ids - injected),
        missing_in_csv=sorted(injected - csv_ids),
        not_injected=sum(1 for r in graph if r["injected"] is not True),
        bad_edges=sum(1 for r in graph if len(r["sources"]) != 1 or r["affects"] < 1),
        bad_overrides=sum(
            1
            for r in ovr
            if r["simulated"] and (len(r["planners"]) != 1 or len(r["forecasts"]) != 1)
        ),
        unlabeled_planners=sum(
            1 for r in people if not str(r["persona"] or "").startswith("simulated")
        ),
    )


@build_step("simulation")
def simulation(ctx: BuildContext) -> bool:
    cfg, console, conn = ctx.cfg, ctx.console, ctx.conn
    paths = output_paths(cfg.paths.processed_dir)
    sales, prices = split_weekly(pd.read_parquet(paths["weekly_sales"]))
    skus = sorted(pd.read_parquet(paths["forecast_set"])["sku"].astype(str).tolist())
    stats = RetryStats()
    res = run_simulation(conn, sales, prices, skus, cfg, cfg.paths.ground_truth_dir, stats)
    check = check_simulation(conn, cfg.paths.ground_truth_dir)
    moved = write_moved(conn, cfg, sales, prices, skus, res.changes, stats)
    n_moved = len(run_query(conn, "sim/moved"))

    table = Table(title="ft build --step simulation (SIMULATED events)")
    table.add_column("What")
    table.add_column("Count", justify="right")
    for kind, n in res.changes["kind"].value_counts().sort_index().items():
        table.add_row(f"Change {kind}", str(n))
    for planner, n in res.overrides["planner"].value_counts().sort_index().items():
        table.add_row(f"Override by {planner}", str(n))
    table.add_row("Planner", str(len(res.planners)))
    for kind, n in (
        pd.Series([r["id"] for r in moved.rows], dtype=str)
        .map(dict(zip(res.changes["id"].astype(str), res.changes["kind"], strict=True)))
        .value_counts()
        .sort_index()
        .items()
    ):
        table.add_row(f"MOVED edges from {kind} (nonzero effect)", f"{n:,}")
    table.add_row("informed_planner qualifying forecasts", str(res.informed_candidates))
    console.print(table)
    fva = Table(title="Override FVA per SIMULATED planner (missing SOLD = 0 units; scratch)")
    for col in ("Planner", "n", "MAE model", "MAE final", "FVA"):
        fva.add_column(col, justify="left" if col == "Planner" else "right")
    for r in res.fva.to_dict("records"):
        fva.add_row(
            str(r["planner"]),
            str(r["n"]),
            f"{r['mae_model']:.2f}",
            f"{r['mae_final']:.2f}",
            f"{r['fva']:+.2f}",
        )
    console.print(fva)
    console.print(
        f"Wrote {cfg.paths.ground_truth_dir / CHANGES_CSV} and "
        f"{cfg.paths.ground_truth_dir / OVERRIDES_CSV}. Check: {check}. "
        f"Retries: {stats.retries} (gave up {stats.gave_up}). {res.seconds:.1f} s."
    )
    console.print(
        f"Explanation evidence (ADR-0023): {len(moved.rows):,} MOVED edges (nonzero of "
        f"{len(moved.effects):,} counterfactual effects; read back {n_moved:,}); refits of "
        f"{len(moved.refit)} cycles, max |refit/stored - 1| = "
        f"{moved.refit['max_rel_diff'].max():.2e}; {moved.seconds:.1f} s."
    )
    return check.ok and n_moved == len(moved.rows)
