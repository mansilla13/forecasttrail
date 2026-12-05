# Progress log, Track A

## 2026-12-04 WP3: planning cycles, LightGBM tweedie, conformal p10/p90, SHAP top-5 + OTHER

**Done**
- `forecast/` implemented: `calendar.py` (cycle ids, as_of, ISO-week arithmetic), `features.py`
  (pure feature panel as known at as_of), `model.py` (LightGBM tweedie, split-conformal
  p10/p90, TreeSHAP via `pred_contrib`, top-k + OTHER), `cycles.py` (input assembly with
  `sim.apply_changes`, graph feature, `run_cycle`, writes, read-back checks), `step.py`
  (`@build_step("cycles")`).
- `sim.apply_changes`: pass-through for an empty changes frame only (`sim.no_changes()` builds
  one with the `plan_changes` columns); non-empty raises `NotImplementedError("WP4")`.
- `features/theme_momentum.cypher` fixed: restricted to `$skus`, each sibling counted once
  (`WITH DISTINCT p, q`; the draft double-counted siblings sharing several themes), divisor
  `$weeks` instead of the hard-coded 4.0.
- Config: `[model]` gained version, season_length, christmas_weeks, theme_momentum_weeks,
  LightGBM hyper-parameters, num_threads, quantiles, conformal_weeks (typed in `ModelCfg`).
- ADR-0007: one model per cycle with horizon as a feature (base value stays on `Cycle`),
  split-conformal quantiles, target-week convention, OTHER lineage.

**Real build** (`ft build --step cycles` on `stores/tmp/track-a`, FT_STORE/FT_RAW_DIR set)
- Wall time 96 s (step 91.4 s). Cycle 2011-W30: 53 s (51.7 s of it is the theme_momentum
  query at ~85 origins x 0.57 s, cached for later cycles); later cycles 2.2-9.2 s each
  (~0.8 s features, ~1.2 s two LightGBM fits + SHAP, 0.4-7.5 s writes). Retries: 0.
- Counts: Cycle 12, Forecast 14,400 (300 SKUs x 4 horizons x 12), DRIVEN_BY 86,400 (6 per
  forecast), REVISES 9,900 (900 per cycle from W31), IN_CYCLE / FOR / TARGETS 14,400 each,
  Driver 13, Source 5, COMPUTED_FROM 13.
- Additivity read back from the graph, every forecast: max |Cycle.base_value + sum(shap) -
  log(value)| = 2.93e-14. Base values 4.072-4.092 (log scale).
- Accuracy over all 12 cycles vs SOLD actuals (missing = 0), h = 1/2/3/4: WAPE 0.638 / 0.668 /
  0.652 / 0.634, bias -0.007 / 0.018 / 0.022 / -0.004, [p10, p90] coverage 0.806 / 0.800 /
  0.803 / 0.796 (nominal 0.80). Rank-1 driver counts: rolling_12 9,561, week_of_year 3,150,
  lag_52 838, price 464, sku_age 213, rolling_4 169, theme_momentum 3, lag_1 2. (Scratch
  measurement, not an eval output; E1/E2 in WP5 produce the reported numbers.)

**Tests** (`tests/test_forecast.py`, 11 tests, ~8 s; model tests on the WP2 real-data slice)
- Leakage: `test_leakage_perturbing_data_after_as_of_changes_nothing` (sales, prices and graph
  SOLD after as_of perturbed -> identical features, graph feature, forecasts, quantiles, SHAP;
  plus a non-vacuity check that a later cycle does see the perturbation),
  `test_features_respect_as_of`.
- Additivity: `test_written_cycles_additivity_and_contract` (every written forecast within 1e-6,
  6 DRIVEN_BY, one IN_CYCLE, OTHER rank 6 with null feature_value, REVISES counts,
  p10 <= value <= p90, Cycle.as_of DATE), `test_built_store_cycles_additivity` (real store),
  `test_top_drivers_rank_and_other_sum`.
- Determinism: `test_determinism_same_seed_same_forecasts`, `test_rerun_is_idempotent` (same
  graph, no duplicate edges after a second run).
- L-d: `test_ld_build_tables_forecast_set_uses_pre_cycle_cutoff` (synthetic raw frame crossing
  cycles.first through `build_tables`).
- Also: `test_twelve_cycles_from_settings`, `test_driver_lineage`,
  `test_apply_changes_passes_empty_frame_through`.
- `make check`: ruff, format, pyright clean; 206 passed.

**Decisions not in the design doc**
- Horizon strategy, quantiles, target week, OTHER lineage: ADR-0007. Origin = last complete
  week L = cycle week - 1; lead from L = h + 1, for training and prediction alike.
- `lag_k` is relative to the origin (lag_1 = last complete week), except `lag_52`
  (= `season_length`), which is aligned to the target week (same week last year).
- `price` = last known weekly price at the origin (forward-filled); no future price plan.
- `sku_age` = weeks from the first selling week in the data known at as_of to the target week.
- `theme_momentum` at origin L = mean weekly units of theme siblings over weeks L-3..L
  (`$as_of` = Sunday ending L). Null when the query returns no row (22 of 300 SKUs at 2011-W30: no theme sibling). It reads SOLD
  from the graph, so WP4 data revisions applied to the sales frame do not reach it.
- Christmas-season flag = target ISO week 38-50 (the weeks where forecast-set volume is
  elevated).
- Drivers (13): lag_1, lag_2, lag_4, lag_52, rolling_4, rolling_12, week_of_year,
  christmas_season, price, sku_age, theme_momentum, horizon, OTHER. Lineage: lags, rolling,
  sku_age -> sales_history; calendar features -> calendar; price -> price_list; theme_momentum ->
  product_graph + sales_history; horizon -> model; OTHER -> none.
- Re-runs delete a forecast's DRIVEN_BY edges before rewriting them (same transaction), so a
  different top 5 leaves no stale edges.
- Shared test edit: `tests/test_load.py` assumed the store and `queries/load/` hold only the base
  graph. Count checks now compare only base labels/types; the retry test counts the 8 base load
  queries. Tracks B/C will hit the same assumption when they add loaders or nodes.

**New queries (for plan §3)**

| Query | Params | Returns |
| --- | --- | --- |
| `features/theme_momentum` | skus, from, as_of, weeks | sku, theme_momentum |
| `forecast/additivity` | none | id, cycle, value, base_value, shap_sum, n_drivers |
| `forecast/in_cycle_counts` | none | id, n_in_cycle |
| `forecast/cycle_summary` | none | cycle, as_of, model_version, base_value, forecasts, revises |
| `forecast/clear_driven_by` | ids | (write) |
| `load/{sources,drivers,cycles,forecasts,driven_by,revises}` | rows | (write) |

`queries/README.md` not edited (new folder `forecast/`: WP3 read-back checks). No golden
outputs yet for the new read queries (they need the committed store, WP8).
