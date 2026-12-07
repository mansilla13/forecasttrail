// WP7b writers invariant: every statistical forecast has exactly one IN_CYCLE edge.
// Params: none. Returns bad (statistical forecasts with 0 or 2+ IN_CYCLE edges).
MATCH (f:Forecast {kind: 'statistical'})
OPTIONAL MATCH (f)-[r:IN_CYCLE]->(:Cycle)
WITH f, count(r) AS k
WHERE k <> 1
RETURN count(f) AS bad
