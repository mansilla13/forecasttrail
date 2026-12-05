"""`ft build --step analogs` (WP6): tune on validation launches, write cold-start Forecasts.

Writes day-0 cold-start Forecast nodes (plan §3 contract) for the launches of
settings.analog.graph_split (default: test), horizons 1..curve_weeks, with BASED_ON edges to the
top `graph_based_on_top` analogs. Tuning reads validation launches only (`method.tune`).
"""

from __future__ import annotations

import time
from typing import Any

import relate

from forecasttrail.analog.method import (
    GraphReader,
    Tuned,
    forecast_rows,
    read_launches,
    tune,
)
from forecasttrail.config import AnalogCfg
from forecasttrail.graph.build import load_rows
from forecasttrail.graph.connection import RetryStats
from forecasttrail.graph.queries import run_query
from forecasttrail.ingest.scopes import VALIDATION
from forecasttrail.steps import BuildContext, build_step


def write_cold_start(
    conn: relate.Connection,
    forecasts: list[dict[str, Any]],
    based_on: list[dict[str, Any]],
    *,
    batch_size: int,
    stats: RetryStats,
) -> tuple[int, int]:
    """Forecast nodes first (their old BASED_ON edges are cleared), then BASED_ON edges."""
    n_f = load_rows(conn, "load/analog/cold_start_forecasts", forecasts, batch_size=batch_size,
                    stats=stats)  # fmt: skip
    n_b = load_rows(conn, "load/analog/based_on", based_on, batch_size=batch_size, stats=stats)
    return n_f, n_b


def tune_on_validation(conn: relate.Connection, cfg: AnalogCfg, processed_dir: Any) -> Tuned:
    reader = GraphReader(conn)
    return tune(reader, read_launches(processed_dir, VALIDATION), cfg)


@build_step("analogs")
def analogs(ctx: BuildContext) -> bool:
    cfg, console = ctx.cfg, ctx.console
    t0 = time.perf_counter()
    tuned = tune_on_validation(ctx.conn, cfg.analog, cfg.paths.processed_dir)
    t_tune = time.perf_counter() - t0
    console.print(f"Tuned on {tuned.n_launches} validation launches: {tuned.params}")
    launches = read_launches(cfg.paths.processed_dir, cfg.analog.graph_split)
    forecasts, based_on = forecast_rows(GraphReader(ctx.conn), launches, tuned, cfg.analog)
    t_fc = time.perf_counter() - t0 - t_tune
    stats = RetryStats()
    n_f, n_b = write_cold_start(
        ctx.conn, forecasts, based_on, batch_size=cfg.build.batch_size, stats=stats
    )
    t_total = time.perf_counter() - t0
    console.print(
        f"{cfg.analog.graph_split} launches: {len(launches)}; wrote {n_f:,} cold-start Forecasts, "
        f"{n_b:,} BASED_ON. Tune {t_tune:.1f} s, forecast {t_fc:.1f} s, total {t_total:.1f} s. "
        f"Retries: {stats.retries} (gave up {stats.gave_up})."
    )
    got = run_query(ctx.conn, "analog/cold_start_counts")
    counts = got[0] if got else {}
    console.print(f"Store: {counts}")
    return (
        counts.get("forecasts") == n_f
        and counts.get("based_on") == n_b
        and counts.get("in_cycle") == 0
        and counts.get("bad_identity") == 0
    )
