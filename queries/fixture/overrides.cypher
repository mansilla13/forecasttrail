// Fixture store: (Planner)-[:MADE]->(Override)-[:ADJUSTS]->(Forecast).
UNWIND $rows AS r
MATCH (pl:Planner {name: r.planner})
MATCH (f:Forecast {id: r.forecast_id})
MERGE (o:Override {id: r.id})
SET o.delta_pct = r.delta_pct, o.reason = r.reason, o.cycle = r.cycle
MERGE (pl)-[:MADE]->(o)
MERGE (o)-[:ADJUSTS]->(f)
