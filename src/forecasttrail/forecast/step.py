"""`ft build --step cycles` (WP3): 12 planning cycles of statistical forecasts with SHAP drivers."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from datetime import date

import pandas as pd
import relate
from rich.table import Table

from forecasttrail.config import ProjectConfig
from forecasttrail.forecast.calendar import model_version, planning_cycles
from forecasttrail.forecast.cycles import (
    CycleResult,
    Previous,
    check_graph,
    run_cycle,
    split_weekly,
    write_lineage,
)
from forecasttrail.graph import RetryStats
from forecasttrail.graph.build import store_counts
from forecasttrail.ingest.pipeline import output_paths
from forecasttrail.sim import model_for_cycle, plan_changes
from forecasttrail.steps import BuildContext, build_step


def run_cycles(  # noqa: PLR0917
    conn: relate.Connection,
    cfg: ProjectConfig,
    sales: pd.DataFrame,
    prices: pd.DataFrame,
    skus: list[str],
    stats: RetryStats,
    on_cycle: Callable[[CycleResult], None] | None = None,
) -> tuple[pd.DataFrame, list[CycleResult]]:
    """Every configured cycle in order, with the SIMULATED change plan applied (WP4).

    `sim.plan_changes` is deterministic, so the simulation step re-plans the same changes. A
    cycle at or after the model_bump uses the bumped model settings and model_version. Every
    write MERGEs on unique ids and DRIVEN_BY is cleared per forecast before it is rewritten, so
    re-running replaces the cycles in place (no duplicate edges). Returns (plan, results).
    """
    write_lineage(conn, cfg, stats)
    planned = planning_cycles(cfg.cycles, cfg.model)
    changes = plan_changes(skus, [c.id for c in planned], cfg.simulation, sales=sales)
    cache: dict[date, pd.DataFrame] = {}
    previous: Previous = {}
    results = []
    for p in planned:
        model = model_for_cycle(cfg.model, changes, p.id, cfg.simulation)
        res = run_cycle(
            conn,
            replace(p, model_version=model_version(model)),
            sales,
            prices,
            skus=skus,
            cfg=cfg.model_copy(update={"model": model}),
            previous=previous,
            stats=stats,
            cache=cache,
            changes=changes,
        )
        previous = res.previous
        results.append(res)
        if on_cycle is not None:
            on_cycle(res)
    return changes, results


@build_step("cycles")
def cycles(ctx: BuildContext) -> bool:
    """Run every configured cycle (simulated changes applied), then read the forecasts back and
    check additivity and edge counts."""
    cfg, console, conn = ctx.cfg, ctx.console, ctx.conn
    t0 = time.perf_counter()
    paths = output_paths(cfg.paths.processed_dir)
    sales, prices = split_weekly(pd.read_parquet(paths["weekly_sales"]))
    skus = sorted(pd.read_parquet(paths["forecast_set"])["sku"].astype(str).tolist())
    stats = RetryStats()
    table = Table(title="ft build --step cycles")
    cols = ("Cycle", "as_of", "Model", "Forecasts", "REVISES", "Base", "Feat s", "Model s")
    for col in (*cols, "Write s"):
        table.add_column(col, justify="left" if col in ("Cycle", "as_of", "Model") else "right")

    def report(res: CycleResult) -> None:
        s = res.seconds
        table.add_row(
            res.cycle.id,
            res.cycle.as_of.isoformat(),
            res.cycle.model_version,
            f"{len(res.forecasts):,}",
            f"{len(res.revises):,}",
            f"{res.forecast.base_value:.4f}",
            f"{s['features']:.1f}",
            f"{s['model']:.1f}",
            f"{s['write']:.1f}",
        )
        console.print(f"cycle {res.cycle.id}: {len(res.forecasts)} forecasts in {s['total']:.1f} s")

    changes, results = run_cycles(conn, cfg, sales, prices, skus, stats, report)
    expected = sum(len(r.forecasts) for r in results)
    console.print(
        f"Simulated change plan applied: {len(changes)} changes "
        f"({changes['kind'].value_counts().sort_index().to_dict()})"
    )
    console.print(table)
    check = check_graph(conn, cfg.model.shap_top_k)
    counts = store_counts(conn)
    console.print(
        f"Read back: {check.forecasts:,} statistical forecasts (expected {expected:,}); "
        f"additivity max |base + sum(shap) - log(value)| = {check.max_additivity_error:.2e}; "
        f"forecasts with != {cfg.model.shap_top_k + 1} DRIVEN_BY: {check.bad_driver_counts}; "
        f"with != 1 IN_CYCLE: {check.bad_in_cycle}."
    )
    console.print(f"Nodes: {counts['nodes']}")
    console.print(f"Relationships: {counts['relationships']}")
    console.print(
        f"Retries: {stats.retries} (gave up {stats.gave_up}). "
        f"Total {time.perf_counter() - t0:.1f} s."
    )
    return check.ok(expected)
