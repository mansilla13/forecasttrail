// ADR-0022: explain/change with week-level change lineage. Same params as explain/change plus
// $eps (settings explain.lineage_epsilon) and the same columns (plan §3): driver, factor,
// source, changes, overrides. Driver ranking, factors, sources, overrides and the base_value row
// are exactly those of explain/change. A Change is listed on a driver row only if, in addition to
// explain/change's conditions (IN_SOURCE the driver's source, AFFECTS $sku,
// c1 < Change.cycle <= c2, the driver's input moved):
// - it ALTERS a week inside the driver's read window for f2: anchor = the last known week
//   L = target - (f2.horizon + 1) ('origin') or the target week ('target'), plus
//   Driver.read_from .. read_to weeks (inclusive). A driver without read_* properties (calendar,
//   sku_age, theme_momentum, OTHER) carries no change. Windows derive from f2's own cycle and
//   horizon, so they end at or before c2's last known week and cannot match another cycle;
// - the driver's |delta| (shap(c2) - shap(c1), log scale) > $eps.
// The base_value row keeps the source-level match (IN_SOURCE model: the model_bump).
// `changes` items are maps {description, effect, effect_cycle, joint_with}, exactly as in
// explain/change (ADR-0023).
MATCH (f2:Forecast {id: $sku + ':' + $c2 + ':' + $week})-[:REVISES]->+(f1:Forecast {cycle: $c1})
MATCH (f2)-[:TARGETS]->(tw:Week)
MATCH (k1:Cycle {id: $c1}), (k2:Cycle {id: $c2})
WITH f1, f2, k1, k2, tw.start AS t2, tw.start - duration({weeks: f2.horizon + 1}) AS l2
CALL (f1, f2, k1, k2, t2, l2) {
  UNWIND [f1, f2] AS f
  MATCH (f)-[:DRIVEN_BY]->(drv:Driver)
  WHERE drv.name <> 'horizon'
  WITH DISTINCT f1, f2, t2, l2, drv
  OPTIONAL MATCH (f2)-[d2:DRIVEN_BY]->(drv)
  OPTIONAL MATCH (f1)-[d1:DRIVEN_BY]->(drv)
  WITH drv, t2, l2, coalesce(d2.shap, 0.0) - coalesce(d1.shap, 0.0) AS delta,
       d1.feature_value IS NULL OR d2.feature_value IS NULL
         OR d1.feature_value <> d2.feature_value AS moved
  ORDER BY abs(delta) DESC, drv.name
  LIMIT 3
  WITH drv, delta, moved,
       CASE drv.read_anchor WHEN 'origin' THEN l2 WHEN 'target' THEN t2 END AS anchor
  OPTIONAL MATCH (drv)-[:COMPUTED_FROM]->(src:Source)
  RETURN drv.name AS driver, delta, src, moved, true AS lineage,
         CASE WHEN anchor IS NULL THEN null
              ELSE anchor + duration({weeks: drv.read_from}) END AS lo,
         CASE WHEN anchor IS NULL THEN null
              ELSE anchor + duration({weeks: drv.read_to}) END AS hi
  UNION ALL
  MATCH (src:Source {name: 'model'})
  RETURN 'base_value' AS driver, k2.base_value - k1.base_value AS delta, src, true AS moved,
         false AS lineage, null AS lo, null AS hi
}
OPTIONAL MATCH (src)<-[:IN_SOURCE]-(ch:Change)-[:AFFECTS]->(:Product {sku: $sku})
  WHERE moved AND ch.cycle > $c1 AND ch.cycle <= $c2
    AND (NOT lineage OR (abs(delta) > $eps AND EXISTS {
      MATCH (ch)-[:ALTERS]->(aw:Week)
      WHERE aw.start >= lo AND aw.start <= hi
    }))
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
