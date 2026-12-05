// WP4: every statistical forecast with the units actually sold in its target week (input of the
// planner personas; only informed_planner reads actual). No SOLD row for the target week = 0
// units (owner FVA rule).
MATCH (f:Forecast {kind: 'statistical'})-[:FOR]->(p:Product)
OPTIONAL MATCH (p)-[s:SOLD]->(w:Week)
  WHERE w.iso = f.target_week
RETURN f.id AS id, f.sku AS sku, f.cycle AS cycle, f.target_week AS target_week,
       f.horizon AS horizon, f.value AS value, coalesce(s.qty, 0) AS actual
ORDER BY id
