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
returns `description`. `tests/params_base.py` still passes `launch_week: 70` for EXPLAIN; a
string in `tests/params_track_b.py` would conflict in `tests/query_params.py` (raises), so the
string is pinned by the test instead; params_base should change to "2011-W09" on main.
Load queries moved to `queries/load/analog/` because `tests/test_load.py` counts
`queries/load/*.cypher` as base-build queries (Track A will hit the same).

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

**Tests** (`make check`: ruff, pyright 0 errors, pytest 223 passed / 10 skipped without a built
store; with `FT_STORE=stores/tmp/track-b` the analog/week-id suites pass 48/48 incl. the goldens):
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
- With `FT_STORE` pointing at a store that has run `analogs`, `tests/test_load.py`'s
  `test_store_counts_match_parquet[built]` and `test_built_store_matches_golden` fail: they expect
  a base-only store (exact node/relationship counts). Same will happen after Track A's cycles.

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
