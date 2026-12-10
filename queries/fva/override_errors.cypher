// FVA CIs: the per-override errors behind fva/by_planner, one row per override in id order (the
// resampling order of the bootstrap; fva_report and `ft eval fva` share it). Same rules as
// fva/by_planner: a target week without SOLD counts as 0 units; final = value x (1 + delta_pct).
// Planners and overrides are SIMULATED. No parameters: it scores every override in the store.
MATCH (pl:Planner)-[:MADE]->(o:Override)-[:ADJUSTS]->(f:Forecast)-[:FOR]->(p:Product)
MATCH (f)-[:TARGETS]->(w:Week)
OPTIONAL MATCH (p)-[s:SOLD]->(w)
WITH o.id AS id, pl.name AS planner, o.reason AS reason, f.value AS value,
     o.delta_pct AS delta_pct, coalesce(s.qty, 0) AS qty
RETURN id, planner, reason,
       abs(value - qty) AS err_model,
       abs(value * (1 + delta_pct) - qty) AS err_final
ORDER BY id
