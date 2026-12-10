# Roadmap: planned after the hackathon

ForecastTrail is a working proof of concept on public data with simulated changes and planners.
These are the next steps I plan, roughly in order of impact. None of them is part of this
submission; every published result comes from the code as it is today.

## Explanations

- **Store every driver, not the top five.** The model has 12 features, so keeping all of them on
  each forecast is cheap. It removes the "rank 5 ↔ 6" boundary effects and lets price changes show
  up even when price is a small driver.
- **Match week-level lineage before ranking.** Check which changed weeks each driver reads first,
  then rank, so a genuine cause isn't dropped by a top-three cut.
- **Rank causes by their measured effect.** The graph already stores each change's counterfactual
  effect (`MOVED`). Separating "measured causes" from "logged but no measurable effect" should
  remove most false blame on no-op changes. This will be pre-registered and evaluated like the rest.

## Forecasting and uncertainty

- **Cold-start intervals on log-scale residuals**, the same split-conformal approach that gives the
  cycle forecasts measured 0.804 coverage, instead of today's wide percentile multipliers.
- **Intermittency features** (weeks since last sale, share of weeks with sales, average order size)
  to close the accuracy gap to Croston on lumpy wholesale demand.
- **A normalized theme-momentum feature** (recent sibling sales vs. their own baseline), for a fairer
  test of whether graph context improves accuracy.
- **Relative FVA** (percent of the model's error) next to the unit FVA, so planners with different
  product mixes compare fairly.

## Tools and safety

- `find_analogs` uses the same tuned parameters as the cold-start forecast, and accepts a launch
  price for text searches.
- FVA only scores weeks whose actuals are known (a `closed` flag on weeks).
- Overrides keep a full audit trail (timestamps, no in-place edits).

## Viewer

- Load the cold-start and FVA data only when their tab opens; add a small forecast-curve chart to
  the cold-start tab; shareable links to a SKU or tab; a responsive layout.

## Toward real use

- Save the fitted model of each planning cycle instead of refitting it.
- A pluggable source of changes, so real data corrections and price lists replace the simulation.
- MCP resources and prompts (schema, available SKUs and cycles, "explain this move" workflows), so AI
  agents need fewer turns to get started.
- A lighter install: drop unused dependencies, optional extras for building and evaluating, and the
  graph file as a release download instead of a committed file.
