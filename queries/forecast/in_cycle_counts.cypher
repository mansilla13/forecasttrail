// WP3 check: number of IN_CYCLE edges per statistical forecast (the contract says exactly one).
MATCH (f:Forecast {kind: 'statistical'})
OPTIONAL MATCH (f)-[r:IN_CYCLE]->(:Cycle)
RETURN f.id AS id, count(r) AS n_in_cycle
