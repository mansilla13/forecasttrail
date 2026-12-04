// Fixture store: Planner nodes (synthetic personas).
UNWIND $rows AS r
MERGE (p:Planner {name: r.name})
SET p.persona = r.persona
