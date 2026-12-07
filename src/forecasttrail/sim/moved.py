"""Explanation evidence (ADR-0023): (Change)-[:MOVED {effect}]->(Forecast).

For every injected change, its counterfactual effect on each forecast of its booking cycle,
computed with exactly E3a's definition (ADR-0020, `forecast.counterfactual.change_effects`: the
cycle's model refit and checked against the stored forecasts, then predicted with and without the
changes booked at that cycle; the model_bump against a model with the pre-bump settings).
effect = (value - value_cf) / value; an edge is written only where the effect is nonzero, so a
change with no edge to a forecast had no measurable effect on it. Called by the simulation step
after it has written the Change nodes (the cycles step has written the forecasts). Explanation-
time fact: no features/ or forecast/ query reads MOVED.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd
import relate

from forecasttrail.config import ProjectConfig
from forecasttrail.forecast.calendar import planning_cycles
from forecasttrail.forecast.counterfactual import change_effects
from forecasttrail.graph import RetryStats, run_query
from forecasttrail.graph.build import load_rows


@dataclass(frozen=True)
class MovedResult:
    rows: list[dict[str, Any]]  # load/moved rows (id, forecast, effect), nonzero effects only
    effects: pd.DataFrame  # every effect of change_effects (zeros included)
    refit: pd.DataFrame  # per-cycle refit checks (cycle, n, max_rel_diff, tolerance, ok)
    seconds: float


def forecast_id(sku: str, cycle: str, target_week: str) -> str:
    """Forecast.id contract (plan §3): sku:cycle:target_week."""
    return f"{sku}:{cycle}:{target_week}"


def moved_rows(effects: pd.DataFrame, changes: pd.DataFrame) -> list[dict[str, Any]]:
    """load/moved rows for the nonzero effects; the forecast is the change's cycle's."""
    cycle_of = dict(zip(changes["id"].astype(str), changes["cycle"].astype(str), strict=True))
    out = []
    for r in effects.to_dict("records"):
        effect = float(r["effect"])
        if effect == 0.0:
            continue
        cid = str(r["change_id"])
        out.append(
            {
                "id": cid,
                "forecast": forecast_id(str(r["sku"]), cycle_of[cid], str(r["target_week"])),
                "effect": effect,
            }
        )
    return sorted(out, key=lambda r: (r["id"], r["forecast"]))


def write_moved(  # noqa: PLR0917
    conn: relate.Connection,
    cfg: ProjectConfig,
    sales: pd.DataFrame,
    prices: pd.DataFrame,
    skus: list[str],
    changes: pd.DataFrame,
    stats: RetryStats,
    tm_cache: dict[date, pd.DataFrame] | None = None,
) -> MovedResult:
    """Compute every change's counterfactual effects (RefitError if a cycle's refit does not
    reproduce its stored forecasts) and write the nonzero ones as MOVED edges."""
    t0 = time.perf_counter()
    stored = pd.DataFrame(run_query(conn, "sim/statistical_forecasts"))
    stored["sku"] = stored["sku"].astype(str)
    cycles = planning_cycles(cfg.cycles, cfg.model)
    effects, refit = change_effects(
        conn, cfg, cycles, sales, prices, skus, changes, stored,
        tm_cache if tm_cache is not None else {},
    )  # fmt: skip
    rows = moved_rows(effects, changes)
    load_rows(conn, "load/moved", rows, batch_size=cfg.build.batch_size, stats=stats)
    return MovedResult(rows, effects, refit, time.perf_counter() - t0)
