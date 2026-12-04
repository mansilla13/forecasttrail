// DRAFT (WP5): forecast value added per planner and reason (positive fva = override helped).
MATCH (pl:Planner)-[:MADE]->(o:Override)-[:ADJUSTS]->(f:Forecast)-[:FOR]->(:Product)-[s:SOLD]->(w:Week)
WHERE w.iso = f.target_week
WITH pl.name AS planner, o.reason AS reason,
     abs(f.value - s.qty) AS err_model,
     abs(f.value * (1 + o.delta_pct) - s.qty) AS err_final
RETURN planner, reason, count(*) AS n,
       avg(err_model) AS mae_model, avg(err_final) AS mae_final,
       avg(err_model) - avg(err_final) AS fva
ORDER BY fva
