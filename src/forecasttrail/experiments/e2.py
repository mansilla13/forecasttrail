"""E2 (WP5): does the graph improve the forecast? Ablation of `theme_momentum` (eval.e2_ablate).

Both arms are the rolling-origin LightGBM backtest of E1 (forecast/backtest.py: clean history,
configured model, refit per cycle; read-only), one with every feature and one without the graph
feature; same seed, same rows, same actuals (missing = 0 units).

dWAPE = WAPE(without) - WAPE(with), per horizon and over all horizons; positive = the graph
feature helps. 95% CI: block bootstrap with SKUs as blocks (every cycle and horizon of a SKU is
resampled together, so the overlapping horizons and the serial dependence within a SKU stay
inside a block), seeded, eval.bootstrap_resamples resamples (ADR-0018).
"""

from __future__ import annotations

import time

import numpy as np
import pandas as pd

from forecasttrail.experiments import backtest_runs
from forecasttrail.experiments.stats import diff_ratio_ci, ratio_ci, resample_counts
from forecasttrail.forecast.backtest import attach_actuals
from forecasttrail.steps import EvalContext, experiment


def ablation_table(
    with_: pd.DataFrame, without: pd.DataFrame, resamples: int, seed: int, level: float
) -> pd.DataFrame:
    """with_/without: sku, cycle, horizon, forecast, actual (same rows) -> dWAPE rows with CIs."""
    keys = ["sku", "cycle", "horizon"]
    m = with_.merge(without, on=[*keys, "actual"], suffixes=("_with", "_without"),
                    validate="one_to_one")  # fmt: skip
    if len(m) != len(with_) or len(m) != len(without):
        raise ValueError("ablation arms cover different rows")
    skus = sorted(m["sku"].unique())
    counts = resample_counts(len(skus), resamples, seed)
    rows = []
    for h in ["all", *sorted(m["horizon"].unique())]:
        sub = m if h == "all" else m.loc[m["horizon"] == h]
        g = pd.DataFrame(
            sub.assign(
                e_with=(sub["forecast_with"] - sub["actual"]).abs(),
                e_without=(sub["forecast_without"] - sub["actual"]).abs(),
            )
            .groupby("sku")[["e_with", "e_without", "actual"]]
            .sum()
            .reindex(skus, fill_value=0.0)
        )
        y = np.asarray(g["actual"], dtype=float)
        e_with = np.asarray(g["e_with"], dtype=float)
        e_without = np.asarray(g["e_without"], dtype=float)
        w = ratio_ci(e_with, y, counts, level)
        wo = ratio_ci(e_without, y, counts, level)
        d = diff_ratio_ci(e_without, y, e_with, y, counts, level)
        rows.append(
            {
                "horizon": str(h),
                "n": len(sub),
                "wape_with": w.value,
                "wape_without": wo.value,
                "d_wape": d.value,
                "d_wape_lo": d.lo,
                "d_wape_hi": d.hi,
            }
        )
    return pd.DataFrame(rows)


@experiment("e2")
def e2(ctx: EvalContext) -> pd.DataFrame:
    ev = ctx.cfg.eval
    t0 = time.perf_counter()
    inp = backtest_runs.inputs(ctx)
    with_ = attach_actuals(backtest_runs.lightgbm(ctx), inp.sales)
    t1 = time.perf_counter()
    without = attach_actuals(backtest_runs.lightgbm(ctx, (ev.e2_ablate,)), inp.sales)
    t2 = time.perf_counter()
    cols = ["sku", "cycle", "horizon", "forecast", "actual"]
    table = ablation_table(
        pd.DataFrame(with_[cols]),
        pd.DataFrame(without[cols]),
        ev.bootstrap_resamples,
        ev.bootstrap_seed,
        ev.ci_level,
    ).assign(
        ablated=ev.e2_ablate,
        n_skus=len(inp.skus),
        n_cycles=len(inp.cycles),
        bootstrap_unit="sku (block)",
        bootstrap_resamples=ev.bootstrap_resamples,
        ci_level=ev.ci_level,
        refit_seconds_without=round(t2 - t1, 1),
    )
    ctx.console.print(table.iloc[:, :7].round(4).to_string(index=False))
    ctx.console.print(
        f"E2: with-arm {t1 - t0:.1f} s (cached if E1 ran first), "
        f"without-arm {t2 - t1:.1f} s (12 refits)."
    )
    return table
