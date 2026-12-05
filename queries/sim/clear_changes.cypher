// WP4: delete every SIMULATED change (injected = true) and its edges before the simulation
// step rewrites the plan, so a re-run with other settings leaves no stale Change.
MATCH (c:Change)
WHERE c.injected = true
DETACH DELETE c
