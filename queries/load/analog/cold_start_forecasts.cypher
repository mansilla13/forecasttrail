// WP6: cold-start Forecast nodes (plan §3 contract): id = sku:cycle:target_week, kind
// 'cold_start', cycle = launch week ISO id, horizon = weeks since launch (1 = launch week),
// value/p10/p90 in units. Identity is FOR + TARGETS (+ BASED_ON, written by
// load/analog/based_on); cold-start forecasts have NO IN_CYCLE. MERGE on the unique id; existing
// BASED_ON edges of a re-written forecast are removed so a re-run leaves exactly the new analogs.
UNWIND $rows AS r
MATCH (p:Product {sku: r.sku})
MATCH (w:Week {iso: r.target_week})
MERGE (f:Forecast {id: r.id})
SET f.sku = r.sku, f.cycle = r.cycle, f.target_week = r.target_week, f.horizon = r.horizon,
    f.kind = 'cold_start', f.value = r.value, f.p10 = r.p10, f.p90 = r.p90
MERGE (f)-[:FOR]->(p)
MERGE (f)-[:TARGETS]->(w)
WITH f
OPTIONAL MATCH (f)-[old:BASED_ON]->(:Product)
DELETE old
