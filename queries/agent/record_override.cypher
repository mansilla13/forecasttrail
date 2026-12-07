// WP7a record_override (the only agent write): a planner adjusts the current statistical
// forecast of $sku for $target_week by $delta_pct (a fraction: 0.2 = +20%).
// Current = the forecast of the highest cycle that forecasts the week (ADR-0013, WP7b decision):
// the latest cycle in normal use; the previous cycle's forecast while a new cycle is still being
// written (two writers through relate serve). Only weeks after the latest cycle's week can be
// adjusted: a week at or before it is in progress or past (actuals known), so an override there
// would be a hindsight edit of an old cycle and would inflate FVA.
// Idempotent: the Override id is deterministic ('ovr:' + planner + ':' + forecast id), so a
// retried or repeated call updates the same Override and never adds a second ADJUSTS / MADE.
// Params: $sku, $target_week, $planner, $delta_pct, $reason. Returns no row when the forecast,
// the planner or an open week does not exist; else override_id, forecast_id, cycle, value,
// adjusted_value.
MATCH (c:Cycle)
WITH max(c.id) AS latest
MATCH (f:Forecast {sku: $sku, target_week: $target_week, kind: 'statistical'})
WHERE f.target_week > latest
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
