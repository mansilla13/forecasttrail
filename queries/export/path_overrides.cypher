// WP8 viewer export: planner Overrides (ADJUSTS) on the forecasts of one SKU for one target week,
// with the Planner who MADE each one. Planners and overrides are SIMULATED (flags returned).
// Params: $sku, $week. Returns id, forecast, cycle, delta_pct, reason, simulated, planner,
// persona, planner_simulated.
MATCH (pl:Planner)-[:MADE]->(o:Override)-[:ADJUSTS]->(f:Forecast {sku: $sku, target_week: $week})
RETURN o.id AS id, f.id AS forecast, o.cycle AS cycle, o.delta_pct AS delta_pct,
       o.reason AS reason, o.simulated AS simulated, pl.name AS planner, pl.persona AS persona,
       pl.simulated AS planner_simulated
ORDER BY id, planner
