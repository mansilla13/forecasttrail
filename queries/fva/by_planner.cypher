// WP5: forecast value added per planner and reason (positive fva = the override helped).
// Owner rule: a target week without a SOLD row counts as 0 units, so every override is scored
// (OPTIONAL MATCH + coalesce). Final forecast = value x (1 + delta_pct). Personas are SIMULATED.
MATCH (pl:Planner)-[:MADE]->(o:Override)-[:ADJUSTS]->(f:Forecast)-[:FOR]->(p:Product)
MATCH (f)-[:TARGETS]->(w:Week)
OPTIONAL MATCH (p)-[s:SOLD]->(w)
WITH pl.name AS planner, o.reason AS reason, f.value AS value, o.delta_pct AS delta_pct,
     coalesce(s.qty, 0) AS qty
WITH planner, reason,
     abs(value - qty) AS err_model,
     abs(value * (1 + delta_pct) - qty) AS err_final
RETURN planner, reason, count(*) AS n,
       avg(err_model) AS mae_model, avg(err_final) AS mae_final,
       avg(err_model) - avg(err_final) AS fva
ORDER BY fva, planner, reason
