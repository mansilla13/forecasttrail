// WP4: SIMULATED planner personas (Planner.persona starts with "simulated:").
UNWIND $rows AS r
MERGE (p:Planner {name: r.name})
SET p.persona = r.persona, p.simulated = true
