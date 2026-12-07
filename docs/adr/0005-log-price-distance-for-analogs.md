# ADR-0005: Analog scoring uses log launch-price distance, not price bands

- Status: accepted
- Date: 2026-12-04

## Context
Day-0 analog search re-ranks vector-similar products by shared themes and price similarity.
The draft scored price as `abs(p.price_band - n.price_band)` with quintile bands (1–5). After
WP1.1 the bands come from launch prices, and many launch prices sit exactly on band edges
(bands hold 709 to 1,103 SKUs). Two products at £2.94 and £2.96 then differ by a full band, while
£1.66 and £2.94 share one. The vector index also had to carry `price_band` as a filter property.

## Options
1. Band distance (draft): coarse, edge effects, depends on how the quintiles fall.
2. Absolute price difference: dominated by expensive products; £1 matters more at £2 than at £20.
3. Log-price distance `abs(log(p.launch_price / n.launch_price))`: continuous, scale-free
   (a 2× price gap costs the same at any price level), symmetric, no edges.

## Decision
Option 3:
`score = sim + w_theme * shared_themes - w_price * abs(log(p.launch_price / n.launch_price))`.
`price_band` stays as a display property only (README, viewer, agent answers); it is not used in
ranking or filters. The vector index `product_desc` declares
`WITH [p.first_sale, p.launch_price, p.curve_complete]`; `curve_complete <= $launch` implements
leakage rule L-b inside `SEARCH`. `w_price` is now per unit of log-price ratio (0.10 means a 2×
price gap costs about 0.07 of cosine similarity); it is tuned on 2010 launches only (WP6).

## Consequences
- No band-edge artefacts; `w_price` keeps its config key but changes meaning (noted in settings).
- `launch_price` must be > 0 for every product (guaranteed by cleaning rule 3); WP2 tests it.
- `launch_price` is a proxy for the list price: it is measured on the first 2 selling weeks,
  i.e. just after launch, so on day 0 it is strictly not yet observed. We accept it as a stand-in
  for the planned list price a planner would know at launch, and say so in the README.
- `log()` in Relate 1.5.0 is the natural log (pinned in tests/test_relate_capabilities.py).

## Score scale (added 2026-12-05, WP6)
Relate's cosine `SEARCH` score is `(1 + cos) / 2` in [0, 1]: orthogonal descriptions score 0.5.
The ranking score keeps `sim` on this scale: it equals `0.5 + (cos + 2 * w_theme * shared_themes
- 2 * w_price * price_dist) / 2`, so the ranking is that of a raw-cosine score with doubled
weights; `w_theme` and `w_price` are tuned on validation launches on the `sim` scale (WP6), so no
rescaling is needed. Curve weights (analog cold-start forecasts, E4) never use the raw score:
they use `2 * score - 1` clipped at 0 (orthogonal analogs weigh 0, identical ones 1).

## What the day-0 gain comes from (owner decisions 2026-12-07, E4 docs round)
Status: accepted. Tuned values below are read from `eval/results/e4_tuning.csv` (rows with
`selected = True`) and `eval/results/e4.csv`; result numbers are in `eval/report.md` (E4), which
is generated from those CSVs.

**(a) Analytic decomposition.** Validation tuning selected `w_theme = 0.0`, `w_price = 0.05`,
`k = 20` for day 0, and `k = 20` for the vector-only kNN baseline (`k_vector`). With these values
fixed, the day-0 analog score is `sim - w_price * price_dist` and the vector-only score is `sim`,
over the same `SEARCH` pool (`analog/day0`, L-b filter) and with the same curve construction
(weights `2 * score - 1` clipped at 0, ADR-0010 §5; weighted mean shape x weighted mean level).
So day-0 analogs and vector-only kNN differ **only** by the launch-price penalty, which changes
both which 20 analogs are chosen and their weights. The theme (graph) bonus got zero weight in
validation tuning. The week-1 level shrink (`shrink = 0.25`, ADR-0010 §4) applies to week 1 only
and plays no part at day 0. Therefore the day-0 gain of analogs over vector-only kNN comes
entirely from the price penalty: a product property (`Product.launch_price`), not a graph
relationship.

**(b) Negative finding: week-1 customer overlap.** The week-1 early-customer evidence (customer
graph, `analog/week1`, design doc query 4) added nothing once the level is rescaled: its tuned
weight `mix` is 0 (best validation WAPE per `mix` in `e4_tuning.csv` rises with `mix`), so the
tuned week-1 analogs are the day-0 ranking (price penalty, `k_week1 = 10`) with the shrunk
week-1 level. Query 4 stays in the repo and in the design doc as an explored option, not a demo
feature; the agent's `find_analogs(mode="week1")` still runs it live.

**(c) Pre-commitment: one sensitivity row, "themes forced on"** (written before any run;
committed before the code that computes it).
- What: the day-0 analog method with `w_theme` set to the smallest nonzero value of
  `analog.grid_w_theme` (derived in code from config, 0.025 in the current grid), and every other
  value fixed at its tuned value (`w_price`, `k`; `mix`, `k_week1`, `shrink`, `k_vector`
  unchanged). No retuning: tuning runs once, as now, and the row reuses its output.
- Where: test launches only (the same launch set as the E4 table), day-0 mode.
- Metrics: day-0 WAPE (weeks 1-8) and 8-week total error, each with a percentile bootstrap CI,
  plus paired differences with CIs against (i) the full method (tuned day-0 analogs) and (ii)
  vector-only kNN. The bootstrap uses the existing `analog.bootstrap_seed`,
  `analog.bootstrap_resamples` and `analog.ci_level`, and the same resample draws as the E4
  table (paired).
- Reporting: in this ADR (results note) and in `eval/report.md` (E4 section) as
  "sensitivity (pre-committed in ADR-0005; method unchanged)".
- **The method does not change, whatever the row shows.** The tuned values stay as selected on
  validation launches; a better test number for the sensitivity row is not a reason to switch,
  since that would tune on the test set.

**Results note (2026-12-07, after the pre-committed run).** The "themes forced on" row is in
`eval/results/e4.csv` (method `analog_themes_forced`) and in the E4 section of `eval/report.md`,
labelled "sensitivity (pre-committed in ADR-0005; method unchanged)"; numbers are only there,
generated from the CSV. Reading: against the full method, the paired 95 % CIs of both day-0 WAPE
and 8-week total error include 0 (forcing the theme bonus on changes nothing measurable); against
vector-only kNN, both CIs stay below 0 (the forced-on row still beats vector-only kNN, as expected
since it keeps the price penalty). This is consistent with (a): the graph theme bonus adds no
measurable day-0 accuracy. As committed, the method is unchanged. The run also reproduced the
other six E4 rows exactly (the row does not touch the tuned values or the main table).
