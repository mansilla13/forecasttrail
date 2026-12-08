// WP4: SIMULATED overrides: (Planner)-[:MADE]->(Override)-[:ADJUSTS]->(statistical Forecast).
// id = "ovr:<planner>:<forecast id>" (same format as track C's record_override); delta_pct is a
// fraction (0.2 = +20%); simulated = r.simulated (true for persona overrides, false for a real
// planner's).
UNWIND $rows AS r
MATCH (pl:Planner {name: r.planner})
MATCH (f:Forecast {id: r.forecast_id})
MERGE (o:Override {id: r.id})
SET o.delta_pct = r.delta_pct, o.reason = r.reason, o.cycle = r.cycle, o.simulated = r.simulated
MERGE (pl)-[:MADE]->(o)
MERGE (o)-[:ADJUSTS]->(f)
