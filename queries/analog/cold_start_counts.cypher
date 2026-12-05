// WP6: checks after writing cold-start forecasts: node count, BASED_ON count, IN_CYCLE count
// (must be 0, plan §3) and forecasts without exactly one FOR and one TARGETS (must be 0).
MATCH (f:Forecast {kind: 'cold_start'})
OPTIONAL MATCH (f)-[b:BASED_ON]->(:Product)
WITH f, count(b) AS nb
OPTIONAL MATCH (f)-[ic:IN_CYCLE]->()
WITH f, nb, count(ic) AS nic
OPTIONAL MATCH (f)-[fo:FOR]->(:Product)
WITH f, nb, nic, count(fo) AS nfor
OPTIONAL MATCH (f)-[ta:TARGETS]->(:Week)
WITH f, nb, nic, nfor, count(ta) AS nta
RETURN count(f) AS forecasts, sum(nb) AS based_on, sum(nic) AS in_cycle,
       sum(CASE WHEN nfor = 1 AND nta = 1 THEN 0 ELSE 1 END) AS bad_identity
