"""E1 (WP5): is the model sound? Rolling-origin backtest over the 12 planning cycles.

Methods (same origins, targets and actuals; forecast/backtest.py, ADR-0018):
- lightgbm: the configured model refit per cycle on clean history (no simulated changes);
- deployed: the statistical forecasts stored in the graph (simulated revisions, price changes
  and the model_bump applied, as the planners saw them);
- seasonal_naive, ets (AutoETS), croston (CrostonClassic) from statsforecast.

Metrics per horizon (1-4) and over all horizons: WAPE = sum|e| / sum y; bias = sum(f - y) / sum y
(positive = over-forecast); MASE = mean over (SKU, cycle) of |e| / scale_sku, scale = in-sample
mean |y_t - y_(t-m)| (m = eval.mase_season) over each SKU's history before the first cycle.
Plus paired differences in WAPE against seasonal naive and against lightgbm (method - reference;
negative = the method is more accurate). CIs: seeded percentile bootstrap over
SKUs (all cycles of a SKU move together), eval.bootstrap_resamples resamples.
"""

from __future__ import annotations

import time

import numpy as np
import pandas as pd

from forecasttrail.config import EvalCfg
from forecasttrail.experiments import backtest_runs
from forecasttrail.experiments.stats import Ci, diff_ratio_ci, ratio_ci, resample_counts
from forecasttrail.forecast.backtest import attach_actuals, baseline_backtest, mase_scale
from forecasttrail.forecast.calendar import week_monday
from forecasttrail.graph import run_query
from forecasttrail.steps import EvalContext, experiment

REFERENCE = "seasonal_naive"
MODEL = "lightgbm"
ORDER = ["lightgbm", "deployed", "seasonal_naive", "ets", "croston"]


def deployed_forecasts(rows: list[dict]) -> pd.DataFrame:
    """sim/statistical_forecasts rows -> backtest COLUMNS (method 'deployed')."""
    df = pd.DataFrame(rows)
    return pd.DataFrame(
        {
            "method": "deployed",
            "sku": df["sku"].astype(str),
            "cycle": df["cycle"].astype(str),
            "horizon": df["horizon"].astype(int),
            "target": pd.to_datetime([week_monday(str(w)) for w in df["target_week"]]),
            "forecast": df["value"].astype(float),
        }
    )


def _per_sku(df: pd.DataFrame, skus: list[str]) -> pd.DataFrame:
    """Per-SKU sums used by every metric (rows aligned to `skus`)."""
    d = df.assign(
        abs_err=(df["forecast"] - df["actual"]).abs(),
        err=df["forecast"] - df["actual"],
        scaled=(df["forecast"] - df["actual"]).abs() / df["scale"],
        has_scale=df["scale"].notna().astype(float),
    )
    d["scaled"] = d["scaled"].fillna(0.0)
    g = d.groupby("sku")[["abs_err", "err", "actual", "scaled", "has_scale"]].sum()
    return pd.DataFrame(g.reindex(skus, fill_value=0.0))


def error_table(scored: pd.DataFrame, ev: EvalCfg) -> pd.DataFrame:
    """scored: method, sku, cycle, horizon, forecast, actual, scale -> metric rows with CIs."""
    skus = sorted(scored["sku"].unique())
    counts = resample_counts(len(skus), ev.bootstrap_resamples, ev.bootstrap_seed)
    level = ev.ci_level
    methods = [m for m in ORDER if m in set(scored["method"])]
    rows = []
    for h in ["all", *sorted(scored["horizon"].unique())]:
        sub = scored if h == "all" else scored.loc[scored["horizon"] == h]
        ref = _per_sku(sub.loc[sub["method"] == REFERENCE], skus)
        lgb = _per_sku(sub.loc[sub["method"] == MODEL], skus)
        for method in methods:
            s = _per_sku(sub.loc[sub["method"] == method], skus)
            cis: dict[str, Ci] = {
                "wape": ratio_ci(s["abs_err"].to_numpy(), s["actual"].to_numpy(), counts, level),
                "bias": ratio_ci(s["err"].to_numpy(), s["actual"].to_numpy(), counts, level),
                "mase": ratio_ci(s["scaled"].to_numpy(), s["has_scale"].to_numpy(), counts, level),
                "d_wape_vs_snaive": diff_ratio_ci(
                    s["abs_err"].to_numpy(), s["actual"].to_numpy(),
                    ref["abs_err"].to_numpy(), ref["actual"].to_numpy(), counts, level,
                ),
                "d_wape_vs_lightgbm": diff_ratio_ci(
                    s["abs_err"].to_numpy(), s["actual"].to_numpy(),
                    lgb["abs_err"].to_numpy(), lgb["actual"].to_numpy(), counts, level,
                ),
            }  # fmt: skip
            row: dict[str, object] = {
                "method": method,
                "horizon": str(h),
                "n": int((sub["method"] == method).sum()),
            }
            for name, ci in cis.items():
                row[name], row[f"{name}_lo"], row[f"{name}_hi"] = ci.value, ci.lo, ci.hi
            rows.append(row)
    return pd.DataFrame(rows)


@experiment("e1")
def e1(ctx: EvalContext) -> pd.DataFrame:
    cfg, ev = ctx.cfg, ctx.cfg.eval
    t0 = time.perf_counter()
    inp = backtest_runs.inputs(ctx)
    model = backtest_runs.lightgbm(ctx)
    t_model = time.perf_counter() - t0
    with ctx.read_store() as conn:
        deployed = deployed_forecasts(run_query(conn, "sim/statistical_forecasts"))
    base = baseline_backtest(cfg, inp)
    t_base = time.perf_counter() - t0 - t_model
    fc = pd.concat([model, deployed, base], ignore_index=True)
    scale = mase_scale(inp.sales, inp.skus, inp.cycles[0].last_week, ev.mase_season)
    scored = attach_actuals(fc, inp.sales).merge(
        scale.rename_axis("sku").reset_index(), on="sku", how="left"
    )
    keys = scored.groupby("method").size()
    if keys.nunique() != 1:  # every method must cover the same (sku, cycle, horizon) rows
        raise RuntimeError(f"methods cover different rows: {keys.to_dict()}")
    table = error_table(scored, ev).assign(
        n_skus=len(inp.skus),
        n_cycles=len(inp.cycles),
        mase_skus=int(np.isfinite(scale.to_numpy(dtype=float)).sum()),
        bootstrap_unit="sku",
        bootstrap_resamples=ev.bootstrap_resamples,
        ci_level=ev.ci_level,
    )
    show = table.loc[table["horizon"] == "all"]
    ctx.console.print(
        show[["method", "wape", "wape_lo", "wape_hi", "mase", "bias", "d_wape_vs_snaive"]]
        .round(3)
        .to_string(index=False)
    )
    ctx.console.print(
        f"E1: LightGBM backtest {t_model:.1f} s (12 refits, cached for E2); "
        f"baselines {t_base:.1f} s."
    )
    return table
