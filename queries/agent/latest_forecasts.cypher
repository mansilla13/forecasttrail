// WP7a override agent: statistical forecasts of the latest cycle (the ones a planner adjusts),
// with the planner's existing override if any. Params: $planner.
// Returns: cycle, sku, target_week, horizon, value, p10, p90, override_delta_pct (null if none).
MATCH (c:Cycle)
WITH max(c.id) AS latest
MATCH (f:Forecast {cycle: latest, kind: 'statistical'})
OPTIONAL MATCH (:Planner {name: $planner})-[:MADE]->(o:Override)-[:ADJUSTS]->(f)
RETURN f.cycle AS cycle, f.sku AS sku, f.target_week AS target_week, f.horizon AS horizon,
       f.value AS value, f.p10 AS p10, f.p90 AS p90, o.delta_pct AS override_delta_pct
ORDER BY sku, target_week
