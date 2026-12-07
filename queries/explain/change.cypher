// WP5: why did the forecast for $sku / $week change between cycles $c1 and $c2 (c1 < c2)?
// Columns (plan §3): driver, factor, source, changes, overrides. Rows, largest |log factor| first:
// - up to 3 drivers ranked by |delta| = shap(c2) - shap(c1) on the log scale, over the union of
//   both forecasts' stored drivers (a driver missing from one top-k counts 0 there). `horizon` is
//   excluded: REVISES pairs differ in horizon by construction (ADR-0007), so its delta is
//   systematic, not a cause (ADR-0016). OTHER can rank but has no lineage: never attributed.
// - one `base_value` row: Cycle.base_value(c2) - base_value(c1), source `model`. With the
//   drivers' deltas it completes the decomposition of log(value) (exact over all stored drivers).
// factor = exp(delta). source = the driver's COMPUTED_FROM source (returned even with no change;
// with several sources, the one carrying a change, else the first by name). changes = injected
// Changes IN_SOURCE that source, AFFECTS $sku, with c1 < Change.cycle <= c2, listed only on a
// driver whose input moved (DRIVEN_BY.feature_value differs, or is unknown on one side): a
// driver with the same input in both forecasts (sku_age, lag_52, calendar for the same target
// week) moved only through the refit and cannot carry a data change (ADR-0016). overrides = the
// overrides on the c2 forecast. The forecast id is sku:cycle:target_week (plan §3 contract).
// Each `changes` item is a map {description, effect, effect_cycle, joint_with} (ADR-0023):
// effect = the change's stored counterfactual effect (Change)-[:MOVED {effect}]->(Forecast) on
// this SKU and target week's forecast of cycle effect_cycle = the change's booking cycle (= f2
// only when effect_cycle = $c2), (value - value_cf) / value as in ADR-0020; null when no MOVED
// edge exists (no measurable effect). joint_with = other non-bump changes of $sku booked in that
// cycle: the effect is then their joint counterfactual (ADR-0020 removes all of them).
MATCH (f2:Forecast {id: $sku + ':' + $c2 + ':' + $week})-[:REVISES]->+(f1:Forecast {cycle: $c1})
MATCH (k1:Cycle {id: $c1}), (k2:Cycle {id: $c2})
CALL (f1, f2, k1, k2) {
  UNWIND [f1, f2] AS f
  MATCH (f)-[:DRIVEN_BY]->(drv:Driver)
  WHERE drv.name <> 'horizon'
  WITH DISTINCT f1, f2, drv
  OPTIONAL MATCH (f2)-[d2:DRIVEN_BY]->(drv)
  OPTIONAL MATCH (f1)-[d1:DRIVEN_BY]->(drv)
  WITH drv, coalesce(d2.shap, 0.0) - coalesce(d1.shap, 0.0) AS delta,
       d1.feature_value IS NULL OR d2.feature_value IS NULL
         OR d1.feature_value <> d2.feature_value AS moved
  ORDER BY abs(delta) DESC, drv.name
  LIMIT 3
  OPTIONAL MATCH (drv)-[:COMPUTED_FROM]->(src:Source)
  RETURN drv.name AS driver, delta, src, moved
  UNION ALL
  MATCH (src:Source {name: 'model'})
  RETURN 'base_value' AS driver, k2.base_value - k1.base_value AS delta, src, true AS moved
}
OPTIONAL MATCH (src)<-[:IN_SOURCE]-(ch:Change)-[:AFFECTS]->(:Product {sku: $sku})
  WHERE moved AND ch.cycle > $c1 AND ch.cycle <= $c2
OPTIONAL MATCH (ch)-[mv:MOVED]->(:Forecast {id: $sku + ':' + ch.cycle + ':' + $week})
WITH f2, driver, delta, src.name AS sname,
     collect(DISTINCT CASE WHEN ch IS NULL THEN null
                           ELSE {description: ch.description, effect: mv.effect,
                                 effect_cycle: ch.cycle,
                                 joint_with: CASE ch.kind WHEN 'model_bump' THEN 0 ELSE COUNT {
                                   MATCH (o:Change)-[:AFFECTS]->(:Product {sku: $sku})
                                   WHERE o.cycle = ch.cycle AND o.id <> ch.id
                                     AND o.kind <> 'model_bump'
                                 } END} END) AS chs
ORDER BY driver, size(chs) DESC, sname
WITH f2, driver, delta, collect(sname)[0] AS source,
     reduce(acc = [], x IN collect(chs) | acc + x) AS changes
OPTIONAL MATCH (pl:Planner)-[:MADE]->(o:Override)-[:ADJUSTS]->(f2)
WITH driver, delta, source, changes, collect(DISTINCT pl.name + ': ' + o.reason) AS overrides
ORDER BY abs(delta) DESC, driver
RETURN driver, exp(delta) AS factor, source, changes, overrides
