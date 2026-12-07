"""E4 (WP6): do analogs beat simpler cold-start methods?

Pseudo-launch backtest: tune on validation launches only (`method.tune`, which refuses any other
split, reading through its own GraphReader), then forecast every test launch at day 0 and after
week 1 with the analog method and both baselines (theme-average curve, vector-only kNN), and score
the first `curve_weeks` weeks. Writes eval/results/e4.csv (the table), e4_tuning.csv (the
validation grid) and e4_intervals.csv (the p10/p90 multipliers per mode and horizon).

With `analog.sensitivity_themes_forced`, e4.csv gets one more row (method `analog_themes_forced`,
day 0 only): the pre-committed "themes forced on" sensitivity of ADR-0005, i.e. the tuned params
with w_theme = the smallest nonzero grid_w_theme, no retuning. The tuned params and the other rows
are unchanged by it.
"""

from __future__ import annotations

import time

import pandas as pd

from forecasttrail.analog.method import (
    GraphReader,
    bootstrap_table,
    evaluate,
    forced_theme_weight,
    read_launches,
    sensitivity_table,
    themes_forced_params,
    tune,
)
from forecasttrail.ingest.scopes import TEST, VALIDATION
from forecasttrail.steps import EvalContext, experiment


@experiment("e4")
def e4(ctx: EvalContext) -> pd.DataFrame:
    cfg = ctx.cfg
    validation = read_launches(cfg.paths.processed_dir, VALIDATION)
    test = read_launches(cfg.paths.processed_dir, TEST)
    t0 = time.perf_counter()
    with ctx.read_store() as conn:
        tuning_reader = GraphReader(conn)
        tuned = tune(tuning_reader, validation, cfg.analog)
        test_skus = {lc.sku for lc in test}
        seen = (tuning_reader.asked_skus() | tuning_reader.returned_skus) & test_skus
        if seen:  # runtime guard on top of the unit test
            raise RuntimeError(f"tuning touched {len(seen)} test launches, e.g. {sorted(seen)[:3]}")
        t_tune = time.perf_counter() - t0
        forced = cfg.analog.sensitivity_themes_forced
        sens = themes_forced_params(tuned.params, cfg.analog) if forced else None
        long = evaluate(GraphReader(conn), test, tuned, cfg.analog, sensitivity=sens)
    t_eval = time.perf_counter() - t0 - t_tune
    table = bootstrap_table(long, cfg.analog)
    if forced:
        sens_row = sensitivity_table(long, cfg.analog, forced_theme_weight(cfg.analog))
        table = pd.concat([table, sens_row], ignore_index=True)
    p = tuned.params
    table = table.assign(
        tuned_on=f"{VALIDATION} ({tuned.n_launches} launches)",
        w_theme=p.w_theme,
        w_price=p.w_price,
        k=p.k,
        mix=p.mix,
        k_week1=p.k_week1,
        k_vector=p.k_vector,
        shrink=p.shrink,
        bootstrap_resamples=cfg.analog.bootstrap_resamples,
    )
    ctx.results_dir.mkdir(parents=True, exist_ok=True)
    tuned.grid.to_csv(ctx.results_dir / "e4_tuning.csv", index=False)
    intervals = pd.DataFrame(
        [
            {"mode": mode, "horizon": h + 1, "p10_mult": q[0, h], "p90_mult": q[1, h]}
            for mode, q in tuned.ratio_q.items()
            for h in range(q.shape[1])
        ]
    )
    intervals.to_csv(ctx.results_dir / "e4_intervals.csv", index=False)
    show = table[["mode", "method", "wape", "wape_lo", "wape_hi", "total_err", "total_err_lo",
                  "total_err_hi"]].round(3)  # fmt: skip
    ctx.console.print(show.to_string(index=False))
    ctx.console.print(
        f"Tuned on {tuned.n_launches} validation launches in {t_tune:.1f} s: {p}; "
        f"test evaluation ({len(test)} launches) {t_eval:.1f} s."
    )
    return table
