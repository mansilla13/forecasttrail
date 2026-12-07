// WP8 viewer export: forecast changes worth showing, one row per (sku, target week, cycle pair).
// A candidate is a revision f1 -> f2 with a logged Change on the product in the window (c1, c2]
// whose Source feeds one of f2's drivers, and a planner Override on some forecast of the same SKU
// and target week (any cycle of the chain): the full path the viewer draws. The SIMULATED model
// bump is skipped (it affects every SKU). Biggest revision first.
// Params: $limit. Returns sku, week, c1, c2, delta, changes, overrides.
MATCH (f2:Forecast {kind: 'statistical'})-[v:REVISES]->(f1:Forecast)
MATCH (f2)-[:FOR]->(:Product)<-[:AFFECTS]-(ch:Change)
WHERE ch.cycle > f1.cycle AND ch.cycle <= f2.cycle AND ch.kind <> 'model_bump'
MATCH (ch)-[:IN_SOURCE]->(:Source)<-[:COMPUTED_FROM]-(:Driver)<-[:DRIVEN_BY]-(f2)
MATCH (:Planner)-[:MADE]->(o:Override)-[:ADJUSTS]->(:Forecast {sku: f2.sku, target_week: f2.target_week})
WITH f2, f1, v, count(DISTINCT ch) AS changes, count(DISTINCT o) AS overrides
RETURN f2.sku AS sku, f2.target_week AS week, f1.cycle AS c1, f2.cycle AS c2, v.delta AS delta,
       changes, overrides
ORDER BY abs(delta) DESC, sku, week, c2
LIMIT $limit
