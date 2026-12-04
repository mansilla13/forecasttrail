// DRAFT (WP5): why did the forecast for $sku / $week change between cycles $c1 and $c2?
// Deltas of SHAP contributions (log scale) per driver; exp(delta) = multiplicative factor.
// Top-k + OTHER storage makes the per-driver deltas sum to the change in log(value) minus the
// change in Cycle.base_value; WP5 must account for the base_value difference between cycles.
MATCH (f2:Forecast {sku: $sku, target_week: $week, cycle: $c2})-[:REVISES]->+(f1:Forecast {cycle: $c1})
MATCH (f2)-[d2:DRIVEN_BY]->(drv:Driver)
OPTIONAL MATCH (f1)-[d1:DRIVEN_BY]->(drv)
WITH f1, f2, drv, d2.shap - coalesce(d1.shap, 0.0) AS delta
ORDER BY abs(delta) DESC
LIMIT 3
OPTIONAL MATCH (drv)-[:COMPUTED_FROM]->(src:Source)<-[:IN_SOURCE]-(ch:Change)-[:AFFECTS]->(:Product {sku: $sku})
  WHERE ch.cycle > $c1 AND ch.cycle <= $c2
OPTIONAL MATCH (pl:Planner)-[:MADE]->(o:Override)-[:ADJUSTS]->(f2)
RETURN drv.name AS driver,
       exp(delta) AS factor,
       src.name AS source,
       collect(DISTINCT ch.description) AS changes,
       collect(DISTINCT pl.name + ': ' + o.reason) AS overrides
