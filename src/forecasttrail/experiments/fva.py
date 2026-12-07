"""FVA (WP5): do planner overrides help? Per planner and per reason, with bootstrap CIs.

Point estimates come from `fva/by_planner` on the store (owner rule: a target week without SOLD
counts as 0 units, so all overrides are scored), regrouped per planner or per reason exactly as
the agent's `fva_report` tool does. CIs: seeded percentile bootstrap over the overrides of each
group (paired: model and final error of the same override stay together). The per-override errors
come from `sim/overrides` + `sim/statistical_forecasts` (same missing-SOLD rule) and must
reproduce the query's numbers (checked at run time).

Every planner is a SIMULATED persona (ADR-0008); informed_planner reads realized actuals, so its
FVA is positive by construction (ADR-0011).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

from forecasttrail.agent.tools import regroup_fva
from forecasttrail.config import EvalCfg
from forecasttrail.experiments.stats import mean_ci, resample_counts
from forecasttrail.graph import run_query
from forecasttrail.steps import EvalContext, experiment

INFORMED = "informed_planner"
BY_CONSTRUCTION = "positive by construction (reads realized actuals)"


def override_errors(overrides: pd.DataFrame, forecasts: pd.DataFrame) -> pd.DataFrame:
    """One row per override: planner, reason, err_model, err_final (missing SOLD = 0 units).

    overrides: sim/overrides rows (planners and forecasts are 1-element lists); forecasts:
    sim/statistical_forecasts rows (id, value, actual)."""
    o = overrides.assign(
        planner=[p[0] for p in overrides["planners"]],
        forecast_id=[f[0] for f in overrides["forecasts"]],
    )
    f = pd.DataFrame(forecasts[["id", "value", "actual"]]).set_axis(
        ["forecast_id", "value", "actual"], axis=1
    )
    m = o.merge(f, on="forecast_id", how="left", validate="many_to_one")
    if bool(m["value"].isna().to_numpy().any()):
        raise ValueError("override without a statistical forecast")
    final = m["value"] * (1.0 + m["delta_pct"])
    return pd.DataFrame(
        {
            "id": m["id"],
            "planner": m["planner"],
            "reason": m["reason"],
            "err_model": (m["value"] - m["actual"]).abs(),
            "err_final": (final - m["actual"]).abs(),
        }
    )


def fva_table(
    query_rows: Sequence[Mapping[str, Any]],
    errors: pd.DataFrame,
    personas: Mapping[str, str],
    ev: EvalCfg,
) -> pd.DataFrame:
    """Per planner and per reason: the query's n / MAE / FVA plus a bootstrap CI on FVA."""
    out = []
    for group_by in ("planner", "reason"):
        for i, row in enumerate(regroup_fva(query_rows, group_by)):
            e = errors.loc[errors[group_by] == row.group]
            if len(e) != row.n or not math.isclose(
                float((e["err_model"] - e["err_final"]).mean()), row.fva, abs_tol=1e-9
            ):
                raise RuntimeError(f"per-override errors do not reproduce fva/by_planner: {row}")
            counts = resample_counts(len(e), ev.bootstrap_resamples, ev.bootstrap_seed + i)
            diff = (e["err_model"] - e["err_final"]).to_numpy(dtype=float)
            ci = mean_ci(diff, counts, ev.ci_level)
            planners = sorted(set(e["planner"]))
            out.append(
                {
                    "group_by": group_by,
                    "group": row.group,
                    "planners": ";".join(planners),
                    "persona": ";".join(personas.get(p, "") for p in planners),
                    "n": row.n,
                    "mae_model": row.mae_model,
                    "mae_final": row.mae_final,
                    "fva": row.fva,
                    "fva_lo": ci.lo,
                    "fva_hi": ci.hi,
                    "share_helped": float(np.mean(diff > 0)),
                    "simulated": True,
                    "note": BY_CONSTRUCTION if INFORMED in planners else "",
                }
            )
    return pd.DataFrame(out)


@experiment("fva")
def fva(ctx: EvalContext) -> pd.DataFrame:
    ev = ctx.cfg.eval
    with ctx.read_store() as conn:
        rows = run_query(conn, "fva/by_planner")
        overrides = pd.DataFrame(run_query(conn, "sim/overrides"))
        forecasts = pd.DataFrame(run_query(conn, "sim/statistical_forecasts"))
        personas = {r["name"]: r["persona"] for r in run_query(conn, "sim/planners")}
    table = fva_table(rows, override_errors(overrides, forecasts), personas, ev)
    show = table[["group_by", "group", "n", "mae_model", "mae_final", "fva", "fva_lo", "fva_hi"]]
    ctx.console.print(show.round(2).to_string(index=False))
    return table
