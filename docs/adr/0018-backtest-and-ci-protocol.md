# ADR-0018: E1/E2 backtest protocol and bootstrap units (E1, E2, FVA)

- Status: proposed (WP5)
- Date: 2026-12-07

## Context
E1 (is the model sound?) and E2 (does theme_momentum help?) need forecasts for the 12 cycles from
comparable models. The graph's forecasts were made on data with SIMULATED changes applied
(revisions, price changes, a model bump from W35), and E2 needs a second arm without the graph
feature. WP5 must not write to the store.

## Decision
- **Backtest** (`forecast/backtest.py`): per cycle, refit the configured LightGBM point model
  on the clean history known at as_of (same features and theme_momentum query as the cycles
  step, no simulated change, configured model settings in every cycle); no conformal or SHAP.
  E2's two arms are this backtest with and without `eval.e2_ablate`. E1 also scores the
  graph's `deployed` forecasts (changes applied) as a separate row. Read-only; the with-arm is
  cached in-process so `ft eval` fits it once.
- **Baselines**: seasonal naive (same week `model.season_length` weeks earlier), AutoETS
  (`eval.ets_season_length` = 1: ~85 weeks of history is less than two 52-week seasons) and
  CrostonClassic (statsforecast 2.1.1, already a dependency). Same origins (last complete week)
  and lead (horizon + 1) as the model.
- **Actuals**: units of the target week, missing = 0 (owner rule, as for FVA).
- **Metrics**: WAPE = sum|e| / sum y, bias = sum(f - y) / sum y, MASE = mean |e| / scale with
  scale = in-sample mean |y_t - y_(t-1)| per SKU before the first cycle (`eval.mase_season`).
- **CIs**: seeded percentile bootstrap, `eval.bootstrap_resamples`, units = SKUs (all cycles and
  horizons of a SKU resampled together). E2 calls this a block bootstrap with SKU blocks: it
  keeps the overlap between horizons and the serial dependence within a SKU inside a block.
  Paired differences (dWAPE) use the same resamples for both methods. FVA: overrides resampled
  within each planner / reason group.

## Consequences
- E1 and E2 measure the model, not the simulated events; `deployed` shows the as-run numbers.
- Blocks over SKUs ignore cross-SKU correlation within a week (a common shock): the CIs may be a
  little narrow. Week blocks would give only 12 x 4 overlapping blocks, too few for a stable CI.
- Runtime: E1 ~100 s (most of it features + theme_momentum queries), E2 ~10 s more.
