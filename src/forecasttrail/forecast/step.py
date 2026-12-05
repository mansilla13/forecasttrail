"""`ft build --step cycles` (WP3): 12 planning cycles of statistical forecasts with SHAP drivers."""

from __future__ import annotations

import time
from datetime import date

import pandas as pd
from rich.table import Table

from forecasttrail.forecast.calendar import planning_cycles
from forecasttrail.forecast.cycles import (
    Previous,
    check_graph,
    run_cycle,
    split_weekly,
    write_lineage,
)
from forecasttrail.graph import RetryStats
from forecasttrail.graph.build import store_counts
from forecasttrail.ingest.pipeline import output_paths
from forecasttrail.steps import BuildContext, build_step


@build_step("cycles")
def cycles(ctx: BuildContext) -> bool:
    """Run every configured cycle in order (REVISES links each to the previous one), then read
    the forecasts back and check additivity and edge counts."""
    cfg, console, conn = ctx.cfg, ctx.console, ctx.conn
    t0 = time.perf_counter()
    paths = output_paths(cfg.paths.processed_dir)
    sales, prices = split_weekly(pd.read_parquet(paths["weekly_sales"]))
    skus = sorted(pd.read_parquet(paths["forecast_set"])["sku"].astype(str).tolist())
    stats = RetryStats()
    write_lineage(conn, cfg, stats)
    cache: dict[date, pd.DataFrame] = {}
    previous: Previous = {}
    table = Table(title="ft build --step cycles")
    for col in ("Cycle", "as_of", "Forecasts", "REVISES", "Base", "Feat s", "Model s", "Write s"):
        table.add_column(col, justify="left" if col in ("Cycle", "as_of") else "right")
    expected = 0
    for cycle in planning_cycles(cfg.cycles, cfg.model):
        res = run_cycle(
            conn,
            cycle,
            sales,
            prices,
            skus=skus,
            cfg=cfg,
            previous=previous,
            stats=stats,
            cache=cache,
        )
        previous = res.previous
        expected += len(res.forecasts)
        s = res.seconds
        table.add_row(
            cycle.id,
            cycle.as_of.isoformat(),
            f"{len(res.forecasts):,}",
            f"{len(res.revises):,}",
            f"{res.forecast.base_value:.4f}",
            f"{s['features']:.1f}",
            f"{s['model']:.1f}",
            f"{s['write']:.1f}",
        )
        console.print(f"cycle {cycle.id}: {len(res.forecasts)} forecasts in {s['total']:.1f} s")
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
