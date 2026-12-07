// WP7b writers invariant: cold-start forecasts belong to no cycle. Params: none.
// Returns forecasts (cold-start forecasts), bad (their IN_CYCLE edges).
MATCH (f:Forecast {kind: 'cold_start'})
OPTIONAL MATCH (f)-[r:IN_CYCLE]->()
RETURN count(DISTINCT f) AS forecasts, count(r) AS bad
