// WP7a record_override (the only agent write): a planner adjusts the latest-cycle statistical
// forecast of $sku for $target_week by $delta_pct (a fraction: 0.2 = +20%).
// Idempotent: the Override id is deterministic ('ovr:' + planner + ':' + forecast id), so a
// retried or repeated call updates the same Override and never adds a second ADJUSTS / MADE.
// Params: $sku, $target_week, $planner, $delta_pct, $reason. Returns no row when the forecast
// or the planner does not exist; else override_id, forecast_id, cycle, value, adjusted_value.
MATCH (f:Forecast {sku: $sku, target_week: $target_week, kind: 'statistical'})
WITH f
ORDER BY f.cycle DESC
LIMIT 1
MATCH (pl:Planner {name: $planner})
MERGE (o:Override {id: 'ovr:' + pl.name + ':' + f.id})
SET o.delta_pct = $delta_pct, o.reason = $reason, o.cycle = f.cycle
MERGE (pl)-[:MADE]->(o)
MERGE (o)-[:ADJUSTS]->(f)
RETURN o.id AS override_id, f.id AS forecast_id, f.cycle AS cycle, f.value AS value,
       f.value * (1 + o.delta_pct) AS adjusted_value
