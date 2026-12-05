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

## WP4 (in progress, 2026-12-05)

- Milestone 1: config `[simulation]` extended (typed in `SimulationCfg`); `sim/__init__.py`
  implemented (plan_changes, apply_changes, model_for_cycle, personas); `sim/step.py`
  (`@build_step("simulation")`); cycles step applies the plan; queries `load/{changes,
  change_affects,planners,overrides}` and `sim/*`. christmas_weeks re-derived from 2010 only:
  [39, 48] (`forecast.features.elevated_season`, see ADR-0008). Tests and rebuild pending.
- Milestone 2: `tests/test_sim.py` (14 tests) green on the fixture slice; `forecast/step.py`
  refactored into `run_cycles` (shared by the step and tests). Real `ft build --step cycles`
  running.
- Milestone 3: real rebuild done. `ft build --step cycles` (plan applied) 1654 s: rewrite writes
  were ~140 s/cycle because DELETE + MERGE of the same DRIVEN_BY edges in one transaction is
  pathological in relate-db 1.5.0 (115.7 s vs 0.23 s as two transactions, measured on a store
  copy). Fixed: `forecast/clear_stale_driven_by` (deletes only edges to drivers that left the
  top-k) in its own transaction, then `load/driven_by` (replaces `forecast/clear_driven_by`).
  `ft build --step simulation` 6.9 s; rerun byte-identical (graph snapshot + both CSVs).

## WP4: Simulation (done 2026-12-05, not committed)

**Built** (`stores/tmp/track-a`, FT_STORE/FT_RAW_DIR set)
- `ft build --step cycles` with the plan applied: 108 s (first-cycle features 60 s for
  theme_momentum; writes 0.4 s/cycle after the DRIVEN_BY fix; the first rebuild before the fix
  took 1654 s). Forecasts and edge counts identical on a second run; additivity 2.31e-14;
  model_version lgbm-tweedie-v1 for W30-W34, v2 from W35 (model_bump_cycle 6) on.
- `ft build --step simulation`: 6.9 s; rerun byte-identical (graph snapshot, both CSVs).
- Counts: Change 49 (data_revision 24, price_change 24, model_bump 1; 48 distinct SKUs),
  IN_SOURCE 49, AFFECTS 348 (48 + 300 for the model_bump); Planner 3; Override 144
  (christmas_booster 48, stockout_fixer 48, random_tweaker 48), MADE 144, ADJUSTS 144.
- `data/ground_truth/changes.csv` (49 rows) and `overrides.csv` (144 rows).

**Tests** `tests/test_sim.py` (14): plan determinism + counts per cycle + labels; revision
eligibility; plan prefix independence of later cycles; apply_changes only touches its cycle and
later (revision persists, price persists, inputs not mutated); empty pass-through; model bump
from its cycle on (feature set fixed); persona determinism + rules + id format; planners
labeled; stockout/christmas-line helpers; elevated_season; christmas_weeks derived from 2010
only (real data); end-to-end on the fixture store (bump persists, cycles rerun adds no edges,
simulation rerun identical graph + CSVs, graph == CSV == plan, sources, AFFECTS); leakage with
changes applied (plus non-vacuity: only the changed SKUs' rows move); built-store check.
`make check`: ruff, format, pyright clean; 235 passed.

**Decisions** (ADR-0008): plan re-derived by both steps; SKUs not reused across cycles;
revision only on SKUs that sold in the revised weeks; extra CSV columns `weeks`, `injected`;
expected_driver `lag_1|rolling_4` kept out of the graph; revision persists in history, price
from the last known week on, SOLD keeps original actuals; model_bump = hyper-parameters only,
persists, AFFECTS all 300 forecast-set products, IN_SOURCE model; theme_momentum stays on
graph SOLD (accepted); Christmas lines = CHRISTMAS theme (1 SKU in the forecast set) + 2010
seasonal sellers (season mean >= 2x year mean); Override.simulated / Planner.simulated = true;
reasons constant per persona; christmas_weeks [38, 50] -> [39, 48] from 2010 only.
`plan_changes` signature: (skus, cycles, sim: SimulationCfg, *, sales=None);
`persona_overrides`: (forecasts, cycle, sim) with extra columns (christmas_line, drop_prior).

**Open (owner)**: stockout_fixer measured FVA -3.1 (hurts), and every as-of-only rule tried
hurts. Proposed fix: make the helping persona an "informed planner" with simulated
private information (moves the forecast part of the way toward the realized actual, with
noise; labeled simulated, uses future data by construction) or accept and report that the
fixer does not help. Also for WP5: the DRAFT `fva/by_planner` drops overrides whose target week
has no SOLD row (n 43-47 of 48); missing SOLD should count as 0 units.

**New queries (for plan §3)**

| Query | Params | Returns |
| --- | --- | --- |
| `load/{changes,change_affects,planners,overrides}` | rows | (write) |
| `sim/clear_changes`, `sim/clear_overrides` | none | (write) |
| `sim/statistical_forecasts` | none | id, sku, cycle, target_week, horizon, value |
| `sim/theme_skus` | theme, skus | sku |
| `sim/changes` | none | id, kind, cycle, sku, magnitude, description, injected, sources, affects |
| `sim/overrides` | none | id, delta_pct, reason, cycle, simulated, planners, forecasts |
| `sim/planners` | none | name, persona, simulated, overrides |
| `forecast/clear_stale_driven_by` (replaces `forecast/clear_driven_by`) | rows (id, drivers) | (write) |

## WP4 fix round (2026-12-05, on 1aae70e, not committed)

- Milestone 1: informed_planner (4th persona) + `sim.override_fva` / `informed_candidates`;
  `sim/statistical_forecasts` now returns `actual` (target-week SOLD, 0 when missing);
  settings: informed_threshold/fraction/noise, stockout_min_delta,
  christmas_derivation_window/baseline_weeks; tests: overrides-never-enter-training,
  `_write_drivers` edge-set replacement, golden harness. Fixture tests green; real rerun next.
- Milestone 2 (done): committed state = 70637d8 WP3, 7d29aa4 WP4, 1aae70e (test_load retry
  test); this round is uncommitted on top of 1aae70e. `ft build --step simulation` rerun (6.1 s;
  cycles not rerun: overrides never enter features or training). Rerun byte-identical; the
  three design personas' overrides and changes.csv unchanged by the fourth persona.
- Counts now: Change 49 (data_revision 24, price_change 24, model_bump 1), AFFECTS 348,
  IN_SOURCE 49; Planner 4; Override 192 = christmas_booster 48, stockout_fixer 48,
  random_tweaker 48, informed_planner 48 (4 per cycle; 2,878 qualifying forecasts:
  actual >= 1.5 x forecast, missing SOLD = 0). `overrides.csv` 192 rows.
- FVA per planner (owner rule: missing SOLD = 0 units; scratch, printed by the step; reported
  FVA comes from WP5): christmas_booster -5.09, stockout_fixer -4.35, random_tweaker -1.49,
  informed_planner +66.19 (by construction). ADR-0011 records the fixer's negative FVA and
  the rule sweep (all 48 cells negative).
- Reviewer notes fixed: (a) `test_write_drivers_replaces_the_edge_set`; (b) fixer minimum
  delta -> `simulation.stockout_min_delta`, elevated_season window / baseline ->
  `model.christmas_derivation_window` / `christmas_derivation_baseline_weeks` (used in
  test_sim); (c) goldens `queries/golden/sim_{changes,overrides,planners,
  statistical_forecasts,theme_skus}.json` ({query, params, limit, total, rows}, first rows by
  the query's ORDER BY) checked by `test_built_store_sim_goldens`; (d) this entry.
- New test `test_overrides_never_enter_features_or_training`: cycles rerun on a store with
  overrides give identical features and forecasts, overrides survive the rerun, and no
  forecast/ module, features/ or forecast/ query, or cycles load query mentions Override or
  ADJUSTS.
- README: short note on the four simulated planners (no numbers).
- `make check` (built store): ruff, format, pyright clean; 350 passed, 2 deselected (llm/cli).

**Plan §3 rows (draft, changed this round)**

| Query | Params | Returns |
| --- | --- | --- |
| `sim/statistical_forecasts` | none | id, sku, cycle, target_week, horizon, value, actual (SOLD qty of the target week, 0 when missing) |

Other WP4 rows unchanged (see the WP4 section above). Owner FVA rule for WP5: a missing SOLD
row for the target week counts as 0 units (the DRAFT `fva/by_planner` still drops them).
