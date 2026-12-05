// WP4: every statistical forecast (input of the planner personas).
MATCH (f:Forecast {kind: 'statistical'})
RETURN f.id AS id, f.sku AS sku, f.cycle AS cycle, f.target_week AS target_week,
       f.horizon AS horizon, f.value AS value
ORDER BY id
