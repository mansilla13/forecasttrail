"""Run planning cycles: assemble inputs as known at as_of, forecast, write to the graph.

Writes go through queries/load/{sources,drivers,cycles,forecasts,driven_by,revises}.cypher
(plus forecast/clear_stale_driven_by), one transaction per batch under `with_retry`; every
write MERGEs on unique keys, so a re-run (same seed) rewrites the same graph.
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, cast

import pandas as pd
import relate

from forecasttrail.config import ProjectConfig
from forecasttrail.forecast.calendar import Cycle, forecast_id, iso_week
from forecasttrail.forecast.features import (
    CycleFeatures,
    build_features,
    driver_reads,
    driver_sources,
)
from forecasttrail.forecast.model import CycleForecast, forecast, top_drivers
from forecasttrail.graph import RetryStats, run_query, transaction, with_retry
from forecasttrail.graph.build import load_rows
from forecasttrail.sim import apply_changes, no_changes

SOURCES = ("sales_history", "price_list", "product_graph", "calendar", "model")
KIND = "statistical"

# (sku, target_week) -> (forecast id, value) of the previous cycle, for REVISES.
Previous = dict[tuple[str, str], tuple[str, float]]


# ---------------------------------------------------------------- inputs


def split_weekly(weekly: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """weekly_sales parquet -> (sales: sku, week_start, qty; prices: sku, week_start, price)."""
    w = weekly.assign(sku=weekly["sku"].astype(str))
    sales = pd.DataFrame(w[["sku", "week_start", "qty"]]).reset_index(drop=True)
    prices = pd.DataFrame(w[["sku", "week_start", "price"]]).reset_index(drop=True)
    return sales, prices


def theme_momentum(
    conn: relate.Connection,
    skus: list[str],
    origins: Iterable[date],
    weeks: int,
    cache: dict[date, pd.DataFrame] | None = None,
) -> pd.DataFrame:
    """features/theme_momentum at each origin (Monday of a complete week).

    Columns: sku, origin, theme_momentum. For origin L the query sees weeks L-(weeks-1) .. L
    ($as_of = the Sunday ending L). `cache` (origin -> rows) avoids re-querying an origin shared
    by several cycles; a cached origin's value only depends on weeks up to that origin.
    """
    parts = []
    for origin in origins:
        if cache is not None and origin in cache:
            parts.append(cache[origin])
            continue
        params = {
            "skus": skus,
            "from": origin - timedelta(weeks=weeks - 1),
            "as_of": origin + timedelta(days=6),
            "weeks": weeks,
        }
        rows = run_query(conn, "features/theme_momentum", params)
        df = pd.DataFrame(rows, columns=pd.Index(["sku", "theme_momentum"]))
        df = pd.DataFrame(
            df.assign(origin=pd.Timestamp(origin))[["sku", "origin", "theme_momentum"]]
        )
        if cache is not None:
            cache[origin] = df
        parts.append(df)
    if not parts:
        return pd.DataFrame(columns=pd.Index(["sku", "origin", "theme_momentum"]))
    return pd.concat(parts, ignore_index=True)


def cycle_origins(sales: pd.DataFrame, cycle: Cycle) -> list[date]:
    start = cast(date, pd.Timestamp(cast(Any, sales["week_start"].min())).date())
    n = (cycle.last_week - start).days // 7
    return [start + timedelta(weeks=i) for i in range(n + 1)]


def cycle_features(
    conn: relate.Connection,
    cycle: Cycle,
    sales: pd.DataFrame,
    prices: pd.DataFrame,
    *,
    skus: list[str],
    cfg: ProjectConfig,
    changes: pd.DataFrame | None = None,
    cache: dict[date, pd.DataFrame] | None = None,
) -> CycleFeatures:
    """The cycle's inputs as known at as_of (WP4 changes applied here), then its feature rows."""
    changes = no_changes() if changes is None else changes
    sales, prices = apply_changes(sales, prices, changes, cycle.id)
    graph = theme_momentum(
        conn, skus, cycle_origins(sales, cycle), cfg.model.theme_momentum_weeks, cache
    )
    return build_features(
        sales, prices, graph, cycle, skus=skus, model=cfg.model, horizons=cfg.cycles.horizons
    )


# ---------------------------------------------------------------- rows


def forecast_rows(cycle: Cycle, fc: CycleForecast) -> list[dict[str, Any]]:
    p = fc.predict
    rows = []
    for sku, target, h, value, p10, p90 in zip(
        p["sku"], p["target"], p["horizon"], p["value"], p["p10"], p["p90"], strict=True
    ):
        week = iso_week(cast(date, pd.Timestamp(target).date()))
        rows.append(
            {
                "id": forecast_id(str(sku), cycle.id, week),
                "sku": str(sku),
                "cycle": cycle.id,
                "target_week": week,
                "horizon": int(h),
                "kind": KIND,
                "value": float(value),
                "p10": float(p10),
                "p90": float(p90),
            }
        )
    return rows


def driven_by_rows(
    forecasts: list[dict[str, Any]], fc: CycleForecast, k: int
) -> list[list[dict[str, Any]]]:
    values = fc.predict[fc.features].to_numpy(dtype=float)
    per_row = top_drivers(fc.contrib, values, fc.features, k)
    return [[{"id": f["id"], **d} for d in ds] for f, ds in zip(forecasts, per_row, strict=True)]


def revises_rows(forecasts: list[dict[str, Any]], previous: Previous) -> list[dict[str, Any]]:
    out = []
    for f in forecasts:
        prev = previous.get((f["sku"], f["target_week"]))
        if prev is not None:
            out.append({"id": f["id"], "previous_id": prev[0], "delta": f["value"] - prev[1]})
    return out


# ---------------------------------------------------------------- writes


def write_lineage(conn: relate.Connection, cfg: ProjectConfig, stats: RetryStats) -> None:
    size = cfg.build.batch_size
    load_rows(conn, "load/sources", [{"name": s} for s in SOURCES], batch_size=size, stats=stats)
    load_rows(conn, "load/drivers", driver_rows(cfg), batch_size=size, stats=stats)


def driver_rows(cfg: ProjectConfig) -> list[dict[str, Any]]:
    """load/drivers rows: name, sources and the read window (ADR-0022; None = reads no week)."""
    reads = driver_reads(cfg.model)
    out = []
    for name, sources in driver_sources(cfg.model).items():
        r = reads.get(name)
        out.append({"name": name, "sources": sources,
                    "read_anchor": r.read_anchor if r else None,
                    "read_from": r.read_from if r else None,
                    "read_to": r.read_to if r else None})  # fmt: skip
    return out


def _write_drivers(
    conn: relate.Connection, groups: list[list[dict[str, Any]]], size: int, stats: RetryStats
) -> None:
    """Rewrite DRIVEN_BY, whole forecasts per batch (never split one): first delete the edges to
    drivers that left a forecast's top-k (own transaction), then MERGE/SET the new edges. Two
    transactions because DELETE + MERGE of the same edges in one transaction is ~500x slower in
    relate-db 1.5.0 (WP4 measurement); a re-run is idempotent either way."""
    per_tx = max(1, size // max(1, max((len(g) for g in groups), default=1)))
    for i in range(0, len(groups), per_tx):
        chunk = groups[i : i + per_tx]
        stale = [{"id": g[0]["id"], "drivers": [r["driver"] for r in g]} for g in chunk if g]
        rows = [r for g in chunk for r in g]

        def clear(stale: list[dict[str, Any]] = stale) -> None:
            with transaction(conn) as tx:
                run_query(tx, "forecast/clear_stale_driven_by", {"rows": stale})

        def load(rows: list[dict[str, Any]] = rows) -> None:
            with transaction(conn) as tx:
                run_query(tx, "load/driven_by", {"rows": rows})

        with_retry(clear, stats=stats)
        with_retry(load, stats=stats)


@dataclass
class CycleResult:
    cycle: Cycle
    forecast: CycleForecast
    forecasts: list[dict[str, Any]]
    drivers: list[list[dict[str, Any]]]
    revises: list[dict[str, Any]]
    seconds: dict[str, float] = field(default_factory=dict)

    @property
    def previous(self) -> Previous:
        return {(f["sku"], f["target_week"]): (f["id"], f["value"]) for f in self.forecasts}


def write_cycle(
    conn: relate.Connection, res: CycleResult, cfg: ProjectConfig, stats: RetryStats
) -> None:
    size = cfg.build.batch_size
    c = res.cycle
    cycle_row = {
        "id": c.id,
        "as_of": c.as_of,
        "model_version": c.model_version,
        "base_value": res.forecast.base_value,
    }
    load_rows(conn, "load/cycles", [cycle_row], batch_size=size, stats=stats)
    load_rows(conn, "load/forecasts", res.forecasts, batch_size=size, stats=stats)
    _write_drivers(conn, res.drivers, size, stats)
    load_rows(conn, "load/revises", res.revises, batch_size=size, stats=stats)


def run_cycle(
    conn: relate.Connection,
    cycle: Cycle,
    sales: pd.DataFrame,
    prices: pd.DataFrame,
    *,
    skus: list[str],
    cfg: ProjectConfig,
    previous: Previous | None = None,
    stats: RetryStats | None = None,
    cache: dict[date, pd.DataFrame] | None = None,
    changes: pd.DataFrame | None = None,
) -> CycleResult:
    """Features as known at as_of, train, forecast horizons, SHAP top-k + OTHER, write."""
    stats = stats if stats is not None else RetryStats()
    t0 = time.perf_counter()
    feats = cycle_features(
        conn, cycle, sales, prices, skus=skus, cfg=cfg, changes=changes, cache=cache
    )
    t1 = time.perf_counter()
    fc = forecast(feats, cfg.model)
    forecasts = forecast_rows(cycle, fc)
    res = CycleResult(
        cycle,
        fc,
        forecasts,
        driven_by_rows(forecasts, fc, cfg.model.shap_top_k),
        revises_rows(forecasts, previous or {}),
    )
    t2 = time.perf_counter()
    write_cycle(conn, res, cfg, stats)
    t3 = time.perf_counter()
    res.seconds = {"features": t1 - t0, "model": t2 - t1, "write": t3 - t2, "total": t3 - t0}
    return res


# ---------------------------------------------------------------- checks


@dataclass(frozen=True)
class GraphCheck:
    forecasts: int
    max_additivity_error: float
    bad_driver_counts: int  # forecasts without exactly k + 1 DRIVEN_BY edges
    bad_in_cycle: int  # statistical forecasts without exactly one IN_CYCLE
    summary: pd.DataFrame  # queries/forecast/cycle_summary

    def ok(self, expected_forecasts: int) -> bool:
        return (
            self.forecasts == expected_forecasts
            and self.max_additivity_error <= 1e-6
            and self.bad_driver_counts == 0
            and self.bad_in_cycle == 0
        )


def check_graph(conn: relate.Connection, k: int) -> GraphCheck:
    """Read every statistical forecast back and verify the SHAP identity and edge counts."""
    rows = run_query(conn, "forecast/additivity")
    err = max(
        (abs(r["base_value"] + r["shap_sum"] - math.log(r["value"])) for r in rows), default=0.0
    )
    bad_drivers = sum(1 for r in rows if r["n_drivers"] != k + 1)
    in_cycle = run_query(conn, "forecast/in_cycle_counts")
    bad_in_cycle = sum(1 for r in in_cycle if r["n_in_cycle"] != 1)
    summary = pd.DataFrame(run_query(conn, "forecast/cycle_summary"))
    return GraphCheck(len(in_cycle), err, bad_drivers, bad_in_cycle, summary)
