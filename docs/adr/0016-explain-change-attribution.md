# ADR-0016: explain/change attribution (horizon excluded, base_value row, moved inputs)

- Status: proposed (WP5)
- Date: 2026-12-07

## Context
`explain/change` (design query 1, plan §3: `driver, factor, source, changes, overrides`) must
name the logged cause of a forecast revision. Findings on the track-A store and from the WP3/WP4
reviews:
- Every REVISES pair differs in horizon by construction (same target week, consecutive cycles),
  so the `horizon` driver has a systematic SHAP delta in every pair (ADR-0007).
- `horizon` was the only driver with lineage to `model`, so excluding it leaves no path for a
  `model_bump` (a Change IN_SOURCE `model` that AFFECTS all 300 SKUs, ADR-0008).
- `Cycle.base_value` is the rest of the log decomposition: base + sum(shap) = log(value). It
  moves by <= 0.006 between ordinary cycles and by -0.097 at the bump (4.091 -> 3.994).
- Top-5 + OTHER storage: a driver can be in one forecast's top 5 and not the other's. The draft
  only looked at f2's drivers.
- `source` was null unless a Change existed (track C gap).
- Source-level lineage is coarse: any `sales_history` driver that moves "carries" a data
  revision, including drivers whose input is identical in both forecasts of a same-target pair
  (`sku_age`, `lag_52`, calendar) and only moved through the refit.

## Options
1. Keep horizon and rank it: it takes a top slot in most pairs, with no logged cause behind it.
2. Compare same-horizon pairs (different target weeks): no longer the question "why did this
   forecast change", and REVISES no longer links them.
3. Exclude horizon, add one `base_value` row (source `model`) with factor exp(delta base_value).

## Decision
Option 3, columns unchanged (plan §3 is not changed; the row set is extended):
- drivers are ranked by |delta| over the union of both forecasts' stored drivers (missing = 0),
  `horizon` excluded, top 3 (ties broken by name); OTHER can rank but has no lineage, so it never
  carries a change;
- one `base_value` row is always returned; all rows are ordered by |log factor|;
- `source` = the driver's COMPUTED_FROM source even with no change (with two sources, the one
  carrying a change, else the first by name);
- a change is listed on a driver only if the driver's input moved: `DRIVEN_BY.feature_value`
  differs between the two forecasts, or is unknown on one side (driver outside that top 5). The
  stricter "both known and different" rule dropped price recall from 0.32 to 0.08 in E3a,
  because price usually enters the top 5 only after the change;
- anchored on `Forecast.id = sku:c2:week` (plan §3 id contract) and `UNWIND [f1, f2]`: 149-749
  db hits, ~10 ms (an `f = f1 OR f = f2` filter scanned 86k).

## Consequences
- The agent tool `explain_change` returns 4 rows (3 drivers + base_value); test and the replay
  fixture session were updated.
- Organic pairs stay silent by construction (changes must AFFECT the SKU within c1 < cycle <= c2).
- The model bump is found through base_value for every SKU in the W34 -> W35 window; this is
  structural (the row is always present), so E3a's bump accuracy measures the graph's linkage,
  not a hard inference.
- Known coarseness: when `sku_age`/`lag_52` enter the top 5 only in one forecast their input is
  "unknown" and they can carry a sales_history revision (right cause, wrong path); E3a reports
  "via expected driver" for that reason. Fix if needed: store each forecast's full feature vector
  or mark target-aligned drivers on the Driver node (build change, not done in WP5).
- `theme_momentum` lists `sales_history` too, although a revision of the SKU never reaches its
  own theme_momentum (siblings only, ADR-0008): same coarseness, same caveat.

## Note (10 Dec): explained factors multiply to the forecast ratio

The owner's live MCP test found that the returned factors did not multiply to the forecast ratio
(21913 W35, W33 -> W34: product 1.72 vs 15.80 / 9.50 = 1.66; 22139 W40, W36 -> W37: 1.78 vs
160.2 / 82.7 = 1.94): the query keeps only the top 3 drivers by |delta| and excludes `horizon`.
The stored decomposition is exact (checked on the store: log(Forecast.value) = Cycle.base_value +
sum of the forecast's stored DRIVEN_BY.shap to ~1e-14; Forecast.value is the raw model output),
so the drivers left out account for the rest.

- `explain/change` (and E3a, which reads it) is unchanged.
- `forecasttrail.explain.complete_rows` appends one row, labeled with the names it combines:
  "remaining stored drivers: lag_52, rolling_12 (combined)" (names sorted; horizon and OTHER
  among them when stored and not already listed). factor = (value(c2) / value(c1)) / product of
  the other factors; source null, no changes; `combines` lists the names. The values and stored
  driver names come from `explain/pair_forecasts`.
- OTHER keeps its meaning (the model's SHAP residual outside a forecast's stored top drivers) and
  its viewer label; the new row names its drivers, so the two cannot be confused.
- The agent tool, MCP, `ft explain` / `ft demo` and the viewer's "Why it changed" show the row
  (the viewer lists it last). All 9,900 consecutive-cycle pairs E3a scores (eval/pair_driver_deltas) multiply to the ratio
  within relative 1e-9 (max observed 4.4e-16).
