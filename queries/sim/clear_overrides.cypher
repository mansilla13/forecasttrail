// WP4: delete every SIMULATED override (simulated = true) and its edges before the simulation
// step rewrites them. Overrides recorded by a real planner (track C) are kept.
MATCH (o:Override)
WHERE o.simulated = true
DETACH DELETE o
