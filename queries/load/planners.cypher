// WP4: planners; simulated = r.simulated (true for the SIMULATED personas, whose
// Planner.persona starts with "simulated:").
UNWIND $rows AS r
MERGE (p:Planner {name: r.name})
SET p.persona = r.persona, p.simulated = r.simulated
