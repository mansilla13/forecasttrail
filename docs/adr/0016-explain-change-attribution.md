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
