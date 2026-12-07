# ADR-0010: Analog cold-start forecasts, choices the design doc left open (WP6)

- Status: accepted (Track B, pending orchestrator review)
- Date: 2026-12-05

## Context
The design doc fixes the analog method (shape x level, day 0 vs week 1, tuning on 2010 launches)
and the Forecast node contract (`id = sku:cycle:target_week`, cold-start `cycle` = launch week).
Several details were open: how week-1 customer evidence is scored, how day-0 and customer scores
mix, what "week 1" is, how p10/p90 are made, which launches go into the graph, and the store-size
budget. A first full run also showed the exact week-1 rescaling is unstable.

## Decisions
1. **Week 1 = the ISO week of `first_sale`** (horizon 1, the fixture convention), weeks 1–8 since
   launch. The week-1 forecast observes only that week: the new product's customers are those with
   `BOUGHT.first_week = launch_week` (the draft query's `$launch_week_plus_1` would have read
   week 2, so it was dropped from `analog/week1`; owner decision 2026-12-05). Week-1 mode is
   scored on weeks 2–8 (week 1 is observed); the 8-week-total error includes the observed week 1
   for every method.
2. **Customer score = cosine** `shared / sqrt(p_customers * n_early)`; the design's `overlap`
   (`shared / p_customers`) is still returned, but ranks 1-customer analogs at 1.0.
3. **Week-1 ranking** over the union of the day-0 pool (50) and the customer pool (200):
   `(1 - mix) * day0_cos / max + mix * cosine / max` (day0_cos = `2 * day0_score - 1` clipped at
   0, see 5), `mix` tuned on validation.
4. **Week-1 level shrink**: `level = expm1((1 - s) log1p(L0) + s log1p(L1))`, L0 = day-0 level,
   L1 = observed week 1 / mean shape week 1; `s` tuned on validation, `s = 1` (the design's exact
   rule) is in the grid. Reason: with exact rescaling (s = 1) the first full run gave test WAPE
   1.71 (CI 0.81–3.62), driven by launches whose mean analog shape has little week-1 mass.
   Baselines in week-1 mode use the same rule and the same tuned `s`.
5. **Similarity weights** are on the raw cosine scale: Relate's SEARCH score is `(1 + cos) / 2`,
   so weights = `2 * score - 1` clipped at 0 (for day 0 the score includes the theme and price
   terms), normalized to 1 (uniform if all are 0); vector-only kNN uses `2 * sim - 1`. A first run
   that weighted by the raw score gave near-uniform weights (all scores ~0.85-0.95). Tuning re-ranks
   one pool per launch in Python with the Cypher score formula (`price_dist` is returned by
   `analog/day0`); a test checks Python and Cypher rankings agree.
6. **p10/p90**: per mode and horizon, empirical 10 % / 90 % quantiles of actual / forecast on the
   validation launches, applied as multipliers. Test coverage is reported in e4.csv.
   **Purge gap** (owner decision 2026-12-05): validation launches end on 2010-11-04
   (`scope.validation_launch_to`), so every validation curve (launch + 8 weeks), and with it the
   tuning objective and these multipliers, ends before the first test launch (2011-01-01);
   launches from 2010-11-05 to 2010-12-31 are in neither split. Tested in
   `test_purge_gap_validation_curves_end_before_test_launches`.
7. **Graph writes**: day-0 forecasts only (the contract's `cycle` = launch week is the day-0
   cycle, and one id per sku/target week leaves no room for a second mode), for the test
   launches only (`analog.graph_split`), with BASED_ON to the top 5 analogs
   (`analog.graph_based_on_top`; `weight` is the analog's weight in the full top-k mix).
8. **Analog pool** includes products whose first weeks are left-censored by the data start
   (first_sale = 2009-12-01): early validation launches have no other eligible analogs. Their
   "launch curve" is a mature-product curve; this biases shape and level and is a known limitation.
9. Load queries live in `queries/load/analog/` (not `queries/load/`): `tests/test_load.py` counts
   `queries/load/*.cypher` as the base build's queries.

## Consequences
- E4 numbers depend on these choices; all tuned values come from validation launches and are
  written to `eval/results/e4_tuning.csv`.
- The agent can show "which analogs and why" for test launches from the graph; week-1 analogs are
  available live through `analog/week1`.
