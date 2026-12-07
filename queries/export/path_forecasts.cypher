// WP8 viewer export: the statistical forecasts of one SKU for one target week (its revision
// chain across cycles) with the REVISES link to the previous cycle's forecast.
// Params: $sku, $week. Returns id, cycle, horizon, value, p10, p90, revises, delta, model_version.
MATCH (f:Forecast {sku: $sku, target_week: $week, kind: 'statistical'})
OPTIONAL MATCH (f)-[v:REVISES]->(prev:Forecast)
OPTIONAL MATCH (f)-[:IN_CYCLE]->(c:Cycle)
RETURN f.id AS id, f.cycle AS cycle, f.horizon AS horizon, f.value AS value, f.p10 AS p10,
       f.p90 AS p90, prev.id AS revises, v.delta AS delta, c.model_version AS model_version
ORDER BY cycle
