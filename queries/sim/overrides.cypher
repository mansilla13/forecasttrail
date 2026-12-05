// WP4 read-back: every Override with its planner (MADE) and adjusted forecast (ADJUSTS).
MATCH (o:Override)
OPTIONAL MATCH (pl:Planner)-[:MADE]->(o)
OPTIONAL MATCH (o)-[:ADJUSTS]->(f:Forecast)
RETURN o.id AS id, o.delta_pct AS delta_pct, o.reason AS reason, o.cycle AS cycle,
       o.simulated AS simulated, collect(DISTINCT pl.name) AS planners,
       collect(DISTINCT f.id) AS forecasts
ORDER BY id
