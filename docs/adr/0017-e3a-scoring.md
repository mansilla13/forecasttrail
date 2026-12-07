# ADR-0017: E3a scoring rules (Cypher-only explainer)

- Status: proposed (WP5); amended by ADR-0020 (counterfactual strata, decoys; the organic
  false-attribution rate is kept only as an implementation check)
- Date: 2026-12-07

## Context
E3 asks: for each injected change, is it the top-1 / top-3 cause; for organic changes, does the
explainer stay silent? Ground truth is data/ground_truth/changes.csv (SIMULATED). Revisions and
price changes persist in later cycles; the model_bump AFFECTS all 300 SKUs; changes booked in the
first cycle (2011-W30) have no previous forecast.

## Decision
- Explainer: `forecasttrail.explain` walks explain/change rows in order and lists each change once
  at its first row; no change = silent. No LLM.
- Injected cases: a change booked at cycle c is scored only on the transition (c-1 -> c), on the
  3 target weeks forecast in both cycles. Unit = change (mean over its 3 pairs). Changes booked
  in the first cycle are reported as unscoreable (4 of 48).
- model_bump: counted as correct in its window. Every SKU's W34 -> W35 pairs are bump cases (unit =
  SKU, 300 units); the window is excluded from the organic set. SKUs with their own change at
  W35 have two true causes; each is scored separately.
- Organic pairs: consecutive-cycle pairs of a SKU with no change booked at c2, outside the bump
  window, whose forecast moved by |log(v2 / v1)| >= `eval.e3a_min_organic_change` (0.1); a seeded
  sample of `eval.e3a_organic_sample` (1,000) to cap query count. False attribution = any cause
  named; model attribution = a cause on the base_value row (must be 0, tested).
- Extra metric "via expected driver": the change was carried by its WP4 `expected_driver`
  (lag_1|rolling_4, price; base_value for the bump), to expose coincidental source matches.
- CIs: seeded percentile bootstrap over units; a zero rate also gets the rule-of-three upper bound
  (3/n), because the bootstrap CI of an all-zero sample is degenerate.

## Consequences
- Top-1 and top-3 coincide for SKU changes: a SKU has at most one change per window (two in the
  bump window), so top-3 adds little. Price misses are cases where the price driver is not
  among the 3 drivers that moved most.
- The organic false-attribution rate is 0 by construction of the query; the sample confirms the
  implementation, not the explainer's judgement. E3b/E3c (LLM) can be compared on the same cases
  (eval/results/e3a_cases.csv).
