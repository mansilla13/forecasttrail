# ADR-0020: E3a counterfactual effect sizes and decoy changes

- Status: accepted (WP5 round 2 review; protocol written before any number was computed)
- Date: 2026-12-07

## Context
The round-1 E3a table (ADR-0017) reported two numbers that hold by construction:
- the organic false-attribution rate of 0: explain/change only lists Changes that AFFECT the
  SKU inside the window, and organic pairs have none;
- model_bump top-1 0.99 / top-3 1.00: the `base_value` row is always returned and carries the
  bump for every SKU in its window (ADR-0016).

It also mixed changes that barely moved the forecast with changes that moved it a lot. A price
change of -15% can leave a forecast almost unchanged, so the explainer missing it is a different
failure from missing a change that moved the forecast by 40%. The owner asked for (1) a
counterfactual effect size per injected change, to stratify top-1/top-3, and (2) decoys: logged
changes that cannot have moved the forecast, so that the false-attribution rate measures the
explainer and not the query's AFFECTS filter.

## Decision

### 1. Counterfactual effect size (per scored pair)
- Scope: the scored pairs of ADR-0017 (a change booked at cycle c, transition c-1 -> c, the
  target weeks forecast in both cycles).
- Model: the cycle-c model is refit exactly as the cycles step fits it (`sim.apply_changes` with
  every change booked up to c, `sim.model_for_cycle`, `forecast.model.fit` with the configured
  seed, `deterministic = true`). Models are not persisted, so before any counterfactual is used
  the refit must reproduce the stored forecasts of cycle c: max |refit / stored - 1| <=
  `eval.e3a_refit_tolerance` (1e-6) over all 1,200 forecasts of the cycle. If a cycle fails, E3a
  stops with an error (no silent deviation). The check is reported per cycle (e3a_refit.csv).
- Counterfactual (no retraining):
  - data_revision / price_change: the same booster predicts the cycle's rows rebuilt from the
    history with the changes booked *at c* removed (earlier cycles' changes kept). A SKU has at
    most one change per cycle (ADR-0008), so for a changed SKU this resets exactly its own
    change's features (lags and rolling means for a revision, price for a price change) to the
    pre-change values; theme_momentum is unaffected (graph SOLD, ADR-0008).
  - model_bump: the cycle's rows as known at c, predicted by a model with the pre-bump settings
    fitted on the same training rows (the "feature" of a model change is the model itself; this
    is the one counterfactual that needs a fit, stated as such).
- Effect of a pair = (value - value_cf) / value, where value is the stored forecast at c.
- Strata: |effect| > `eval.e3a_effect_threshold` (0.05) = "material", else "immaterial".
  Top-1 / top-3 are reported per change kind and stratum (unit = change, or SKU for the bump;
  a unit's score = mean over its pairs in the stratum; bootstrap over units). The raw
  unstratified numbers stay in the table (price changes 0.318).

### 2. Decoy changes (false attribution)
- Candidates: organic (sku, cycle c) transitions as in ADR-0017 (no change booked for the SKU at
  c, not the model_bump cycle, at least one pair with |log(v2/v1)| >= e3a_min_organic_change).
  The decoy is scored on those moved pairs.
- Draw: `eval.e3a_decoys_per_kind` (50) per kind, distinct SKUs, seeded with
  `eval.e3a_sample_seed` (a new key; the organic implementation-check sample uses it too).
- Kinds (no-op by construction; sales data and cycles are not touched):
  - `price_change`, magnitude 0.0 (a logged +0% list-price change), IN_SOURCE price_list;
  - `data_revision` of one week `eval.e3a_decoy_revision_offset` (24) weeks before the cycle's
    last known week, magnitude drawn from `simulation.revision_range`, IN_SOURCE sales_history.
    The offset is validated to lie outside every lag and rolling window and outside the
    target-aligned lag_52 weeks of horizons 1-4, so no prediction-row feature could read it.
  Descriptions use the real wording ("Simulated: ..."); the graph flags them `injected = true`,
  `decoy = true`; AFFECTS + IN_SOURCE as real changes.
- Where: only in a scratch copy of the working store (copied to a temporary directory under
  `paths.tmp_stores`, deleted after E3a; queries/eval/decoy_changes.cypher). E3a refuses to
  write if the scratch path is the working or committed store. The working store, the committed
  .rl, the demo and the agent never see decoys (test: no `decoy` Change in the built store).
  Ground truth: eval/results/e3a_decoys.csv.
- Metric: false attribution at k = share of decoys the explainer names among its top-k causes
  (unit = decoy, mean over its pairs; seeded bootstrap CI), per kind and overall.

### 3. Reporting
- eval/report.md shows the round-1 E3a table unchanged, then the stratified table, then the decoy
  table. The organic line stays only as an "implementation check" (0 by construction).
- One sentence each labels as "by construction": model-change detection through the base_value
  row, and the informed planner's FVA. Per change kind, the report says what top-1 measures
  (data_revision: source-level linkage, any moved sales_history driver; price_change: the price
  driver, the only price_list driver; model_bump: the base_value row).
- Report text takes counts, horizons, windows and CI levels from the CSVs/config; the one-sided
  upper bound for a zero rate is -ln(1 - ci_level) / n (= 3/n at 95%).

## Consequences
- E3a now refits every cycle with a booked change (12, the first cycle's effects are unused)
  with two feature builds each, plus one pre-bump model: 72-80 s more (measured over two runs).
- Decoys are never applied to data, so they are no-ops whatever the revision offset; the
  offset only matters for a future week-level lineage.
- Expected weakness made visible: source-level lineage lets a decoy data revision ride on any
  sales_history driver that moved. A fix (change-level week lineage) is out of WP5 scope.
