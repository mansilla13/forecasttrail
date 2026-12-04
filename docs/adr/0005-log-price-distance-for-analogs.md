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
