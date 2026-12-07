# Progress, Track B (WP6: analogs, cold-start forecasts, E4)

Branch `track-b` (from 3dfe760), store `stores/tmp/track-b`. Log, newest milestone last.

## Milestone 1 (2026-12-05): method, queries, tests; lint + types green

- Queries: `analog/day0` (+ `price_dist` column, tie-break `sku`), `analog/week1` (rewritten for
  L-a/L-b, ISO-string `$launch_week`, `description`, `cosine`), new `analog/curves`,
  `analog/products`, `analog/eligible`, `analog/cold_start_counts`, `load/cold_start_forecasts`,
  `load/based_on`.
- Code: `analog/method.py` (pools, ranking, curves, tuning, evaluation, bootstrap, graph rows),
  `analog/step.py` (`@build_step("analogs")`), `experiments/e4.py` (`@experiment("e4")`).
- Tests: `tests/test_analog.py` 16 passed (L-a, L-b, tuning isolation, curves, contract writes).
- First full run (before week-1 shrink): week-1 rescaling with the exact rule blew up on launches
  whose mean analog shape has little week-1 mass (WAPE 1.71, CI 0.81–3.62). Added a tuned
  log1p shrink between the day-0 level and the week-1 rescaled level (shrink = 1 is the design
  doc's exact rule; it is in the grid).

## Milestone 2 (2026-12-05): `ft eval e4` on stores/tmp/track-b

`FT_STORE=stores/tmp/track-b uv run ft eval e4`: wall 407 s (tune 161 s on 526 validation
launches, test evaluation 260 s on 491 launches), max RSS 0.8 GB. Writes `eval/results/e4.csv`
(6 rows) and `eval/results/e4_tuning.csv` (204 grid rows). Runtime guard: the tuning reader saw
no test launch (as `$new`, in `$skus`, or in any returned row).

Coordinator additions handled: `analog/week1` compares ISO-string weeks (`$launch_week` =
'2011-W02'), `find_analogs` refuses a non-string week (`test_week1_launch_week_is_an_iso_string`),
returns `description`; `tests/params_base.py` passes `launch_week: "2011-W09"` (fixed on main).
Load queries live in `queries/load/analog/` (at the time `tests/test_load.py` counted
`queries/load/*.cypher` as base-build queries).

## Milestone 3 (2026-12-05): week ids, score scale, PROFILE

- **Week ids** (`tests/test_week_ids.py`, 29 passed): ingest labels (`clean.week_start` +
  `clean.iso_week_label`) are `^\d{4}-W\d{2}$` with the ISO week-year (2010-01-01 → 2009-W53,
  2012-01-01 → 2011-W52); sorting ids as strings = sorting dates across 2009/10, 2010/11,
  2011/12 (equal ids within a week); round trip through `clean.iso_week_monday`; `analog.method.
  iso_week_id` agrees; the processed parquet (`week_iso`, `first_week`) matches. Ingest is correct.
- **Score scale**: Relate's cosine SEARCH score is (1 + cos) / 2. Curve weights now use
  `cosine_weight = clip(2 * score - 1, 0)` (day 0: score incl. theme/price terms; vector kNN:
  sim; week-1 mix: day-0 part on this scale). Ranking keeps `sim` (tuned weights absorb the
  factor 2; ADR-0005 "Score scale"). Test `test_orthogonal_analog_weighs_zero_identical_weighs_one`
  (fixture `ortho_graph`, 2-d vectors). Documented in day0.cypher, week1.cypher, ADR-0005, README.
  E4 and the build were re-run after this change (numbers below are the post-change ones).
- **PROFILE** on stores/tmp/track-b, all 491 test launches (script in the scratchpad, summing
  `actual.db_hits` over the plan tree of `PROFILE` + query):

| Query | $k | db hits median / p95 / max | ms median / p95 / max | total s |
| --- | --- | --- | --- | --- |
| analog/day0 | 50 | 247 / 331 / 419 | 3.1 / 4.2 / 15.5 | 1.6 |
| analog/week1 | 200 | 487,829 / 491,967 / 498,469 | 547 / 1,285 / 1,774 | 283 |
| analog/week1 | 10 | 487,829 / 491,967 / 498,469 | 543 / 1,386 / 2,006 | 295 |

  day0: index seek on sku, vector SEARCH (50 rows, ~3 ms), theme expand 227 hits. week1: ~99 %
  of hits are the `p_customers` expand (`(p)<-[b3:BOUGHT]-()` with `first_week < $launch_week`,
  e.g. 487k hits / 345k rows for 2,457 candidates of 23406); `$k` does not matter (the count is
  needed before ranking). No index helps: the L-a filter is on a relationship property and the
  count must be as of the launch week, so it cannot be precomputed on Product. 0.5 s median is
  acceptable for agent use; E4 runs it once per launch.

## Milestone 4 (2026-12-05): WP6 done — build, E4, contracts, decisions

**Runs** (stores/tmp/track-b, after the score-scale change):
- `ft build --step analogs`: wall 469 s (tune 175 s on 526 validation launches, forecast 307 s
  on 491 test launches), max RSS 0.8 GB, 0 retries. Wrote **3,928 cold-start Forecasts** (491 test
  launches × 8 horizons, day 0) and **19,640 BASED_ON** (top 5 per Forecast); store check:
  IN_CYCLE 0, every Forecast has one FOR and one TARGETS. Directory store 39 → 40 MB.
- `ft eval e4`: wall 461 s (tune 186 s, test evaluation 292 s), max RSS 0.8 GB.

**Tuned on validation (526 launches, 2010) only**: w_theme 0.0, w_price 0.05, k 20; week 1:
mix 0.25, k_week1 20, shrink 0.5; vector-only kNN k 20 (grid in `eval/results/e4_tuning.csv`).
The theme bonus does not help on validation (w_theme 0 wins); customer evidence helps a little
(mix 0.25 vs 0: validation WAPE 0.905 vs 0.907 before the score-scale change).

**E4 (test launches, 2011, n = 491; 95 % percentile bootstrap over launches, 2,000 resamples,
seed 2026; Δ = baseline − analog, paired, positive = analog better)** from `eval/results/e4.csv`:

| Mode | Method | Weeks | WAPE (curve) | 8-week total error | WAPE wk 2–8 | Δ WAPE | Δ total error | p10–p90 coverage |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| day0 | analog | 1-8 | 0.988 [0.935, 1.043] | 0.822 [0.734, 0.895] | 0.894 [0.844, 0.946] | — | — | 0.938 |
| day0 | theme_avg | 1-8 | 0.974 [0.941, 1.005] | 0.829 [0.761, 0.889] | 0.898 [0.872, 0.926] | -0.014 [-0.065, +0.028] | +0.007 [-0.046, +0.057] |  |
| day0 | vector_knn | 1-8 | 1.058 [0.997, 1.148] | 0.899 [0.814, 0.974] | 0.954 [0.900, 1.020] | +0.070 [+0.017, +0.147] | +0.077 [+0.021, +0.155] |  |
| week1 | analog | 2-8 | 0.803 [0.754, 0.879] | 0.645 [0.564, 0.714] | 0.803 [0.754, 0.879] | — | — | 0.962 |
| week1 | theme_avg | 2-8 | 0.833 [0.794, 0.896] | 0.724 [0.666, 0.775] | 0.833 [0.794, 0.896] | +0.029 [+0.010, +0.049] | +0.079 [+0.055, +0.112] |  |
| week1 | vector_knn | 2-8 | 0.797 [0.771, 0.827] | 0.686 [0.594, 0.773] | 0.797 [0.771, 0.827] | -0.006 [-0.055, +0.023] | +0.042 [+0.017, +0.061] |  |

Reading: at day 0 the hybrid analog beats vector-only kNN (CI excludes 0) and ties the
theme-average curve. After week 1 it beats the theme average on both metrics and vector-only kNN
on the 8-week total (curve WAPE tied). Week-1 information cuts weeks 2–8 WAPE from 0.894 to 0.803.
WAPE near 1 at day 0 means cold-start levels are hard (intermittent, skewed launches). p10/p90
over-cover (0.94–0.96 vs nominal 0.80): the validation multipliers are wide.

**Tests** (after the rebase onto f74bdcb and the review fixes; `FT_STORE=stores/tmp/track-b
make check`: ruff, pyright 0 errors, pytest **345 passed, 2 deselected**; `tests/test_analog.py`
23 tests, `tests/test_week_ids.py` 29):
- L-a: `test_la_late_customers_change_neither_shared_nor_p_customers`.
- L-b: `test_lb_day0_excludes_candidate_completing_one_day_after_launch`,
  `test_lb_week1_excludes_candidate_completing_one_day_after_launch`,
  `test_pool_shapes_sum_to_one_and_candidates_precede_launch`.
- Tuning isolation: `test_tuning_reads_only_validation_launches` (asserts on every `$new`,
  `$skus` and returned SKU), `test_tune_refuses_test_launches`; plus the runtime guard in e4.
- Week 1 reads only week 1: `test_forecasts_ignore_new_product_weeks_after_week1`.
- Score scale: `test_orthogonal_analog_weighs_zero_identical_weighs_one`.
- Others: curve shape/level/shrink, Python re-rank = Cypher ranking, E4 table determinism,
  Forecast contract + idempotent writes, ISO-string `$launch_week`, goldens
  (`queries/golden/analog_22957.json`), `tests/test_week_ids.py`.

**Queries for plan §3** (new or changed):

| Query | Params | Returns |
| --- | --- | --- |
| `analog/day0` (changed) | new, launch (DATE), w_theme, w_price, k | sku, description, sim, shared_themes, price_dist, score |
| `analog/week1` (changed) | new, launch (DATE), launch_week (ISO string), k | sku, description, shared_customers, p_customers, overlap, cosine |
| `analog/curves` | skus | sku, first_sale, week_iso, week_start, qty |
| `analog/products` | skus | sku, first_sale, curve_complete, launch_price, themes |
| `analog/eligible` | launch (DATE) | sku, first_sale, curve_complete, launch_price, themes |
| `analog/cold_start_counts` | none | forecasts, based_on, in_cycle, bad_identity |
| `load/analog/cold_start_forecasts` | rows: id, sku, cycle, target_week, horizon, value, p10, p90 | — |
| `load/analog/based_on` | rows: id, analog, weight, method, rank | — |

`analog/week1` no longer reads `$launch_week_plus_1` (it would let week-2 buyers in; ADR-0010 §1);
callers that still pass it are fine (Relate ignores unused parameters, checked).
Cold-start Forecasts: `id = sku:launch_week:target_week`, `cycle` = launch week, `horizon` 1–8
(1 = launch week), `kind` 'cold_start', `value`/`p10`/`p90` in units, FOR + TARGETS, no IN_CYCLE,
BASED_ON {weight, method 'day0', rank 1–5}.

**Decisions not in the design doc**: ADR-0010 (week-1 definition, customer cosine, mix, week-1
level shrink, raw-cosine weights, p10/p90 method, day-0-only test-launch graph writes with top-5
BASED_ON, censored analogs kept, `queries/load/analog/`); ADR-0005 "Score scale" section; config
keys appended in `[analog]` (pools, grids, bootstrap, graph_split, graph_based_on_top).
Stub change: `analog.cold_start_curve(shapes, levels, weights, week1_obs, shrink)` and
`find_analogs(reader, launch, mode, k, ...)` replace the WP0 signatures (no other callers).


## Review fix round (2026-12-05, on 9e94c86)

- B1: goldens for every new query on the built store, written and checked by shared code
  (`tests/goldens_track_b.py`, `python -m tests.goldens_track_b`; trailing newline):
  `analog_22957.json` (day0, week1; unchanged), `analog_curves_22957.json` (analog/curves and
  analog/products for 22957, 35914, 22148), `analog_eligible_22957.json` (4,025 rows + sha256 of
  the sorted skus), `analog_cold_start_counts.json` (3,928 / 19,640 / 0 / 0; skipped when the
  analogs step has not run). Tests: `test_built_store_analog_goldens[...]`,
  `test_built_store_cold_start_counts_golden`, `test_golden_files_end_with_a_newline`.
- N1: ADR-0010 §6 notes that validation outcomes reach late Feb 2011 (calendar split).
- N3: a `$pool` parameter works inside SEARCH, but a missing parameter is an error
  (`ParameterMissing`), so adding it would break every analog/day0 caller (agent tools,
  tests/test_load.py). Kept the literal `LIMIT 50`, added `config.DAY0_SEARCH_LIMIT` and a validator
  (`k, grid_k <= day0_pool <= 50`), commented the coupling in day0.cypher; test
  `test_day0_search_limit_matches_config`.
- N4: e4.csv now has a `shrink` column (re-ran `ft eval e4`, 439 s wall): every other column and
  e4_tuning.csv are byte-for-byte identical to the previous run; no E4 number changed.
- N5: params_track_b.py comment fixed. N7: counts above updated.

## Milestone 5 (2026-12-05/07): owner decisions — week-1 equality, purge gap

- `analog/week1`: the new product's customers are `b.first_week = $launch_week` (equality; no
  `$launch_week_plus_1` anywhere in Track B code; agent/tools.py still passes it, harmless, WP7b).
  The week-2 buyer (c4) stays excluded in `test_la_late_customers_change_neither_shared_nor_p_customers`.
- **Purge gap**: `scope.validation_launch_to` 2010-12-31 → 2010-11-04. Test
  `test_purge_gap_validation_curves_end_before_test_launches` (config-driven: validation_launch_to
  + curve_weeks < test_launch_from, and the same for max validation launch in launch_set).
- **What the split change touched** (this worktree only, `ft data --force`, 36 s): only
  `data/processed/launch_set.parquet` (`split` column: 67 launches validation → none),
  `data/processed/provenance.json` (counts, run_at) and `data/README.md` (generated table). The
  other parquets are identical (frame-equal; git sees them unchanged), `is_launch` membership is
  unchanged, so the base graph, Product properties and `queries/golden/base_counts.json` do not
  change; the store needed no rebuild. Launch split now 1,164 = 459 validation / 491 test /
  214 none (was 526 / 491 / 147).
- Re-ran `ft build --step analogs` (353 s wall; 3,928 Forecasts, 19,640 BASED_ON, checks pass)
  and `ft eval e4` (373 s wall). e4 also writes `eval/results/e4_intervals.csv` (p10/p90
  multipliers per mode and horizon).
- Tuned params, before (526 validation launches) → after (459): w_theme 0.0 → 0.0, w_price 0.05
  → 0.05, k 20 → 20, mix 0.25 → **0.0**, k_week1 20 → **10**, shrink 0.5 → **0.25**, kNN k 20 → 20.
  p90 multipliers day 0 [1.84, 6.93, 4.89, 25.1, 64.2, 8.86, 7.07, 7.86] → [1.94, 7.07, 4.91,
  28.1, 75.5, 9.70, 8.01, 9.48]; week 1 [1.32, 10.6, 7.80, 40.3, 94.0, 14.8, 10.2, 14.2] →
  [1.86, 9.25, 7.58, 65.4, 74.2, 15.8, 13.0, 14.8]; p10 multipliers are 0 from week 2 on
  (intermittent sales) both times, week 1: day0 0.025 → 0.026, week1 0.148 → 0.062.
  With the purge gap the customer graph is no longer chosen for week 1 (mix 0).
- E4 after the purge gap (test n = 491; Δ = baseline − analog):

| Mode | Method | WAPE | 8-week total error | Δ WAPE | Δ total error | p10–p90 cov. |
| --- | --- | --- | --- | --- | --- | --- |
| day0 | analog | 0.988 [0.935, 1.043] | 0.822 [0.734, 0.895] | — | — | 0.942 |
| day0 | theme_avg | 0.974 [0.941, 1.005] | 0.829 [0.761, 0.889] | -0.014 [-0.065, +0.028] | +0.007 [-0.046, +0.057] |  |
| day0 | vector_knn | 1.058 [0.997, 1.148] | 0.899 [0.814, 0.974] | +0.070 [+0.017, +0.147] | +0.077 [+0.021, +0.155] |  |
| week1 | analog | 0.803 [0.775, 0.836] | 0.677 [0.571, 0.772] | — | — | 0.952 |
| week1 | theme_avg | 0.828 [0.811, 0.848] | 0.754 [0.677, 0.827] | +0.025 [-0.004, +0.052] | +0.077 [+0.040, +0.125] |  |
| week1 | vector_knn | 0.810 [0.786, 0.836] | 0.720 [0.626, 0.810] | +0.007 [-0.015, +0.028] | +0.043 [+0.017, +0.073] |  |

  Day-0 rows are unchanged (same day-0 params; coverage 0.938 → 0.942). Week 1 changed: analog
  total error 0.645 → 0.677; vs theme average the WAPE gain is no longer significant (CI now
  includes 0), the total-error gain stays; vs vector kNN the total-error gain stays.
- `FT_STORE=stores/tmp/track-b make check`: ruff, pyright clean, pytest **346 passed, 2 deselected**.
