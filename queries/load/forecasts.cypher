// WP3: statistical Forecast nodes (plan §3 contract) with FOR, TARGETS and exactly one IN_CYCLE.
// id = sku:cycle:target_week; value, p10, p90 in units (not log scale). MERGE on the unique id;
// a forecast belongs to one cycle by id, so re-running never adds a second IN_CYCLE.
UNWIND $rows AS r
MATCH (p:Product {sku: r.sku})
MATCH (w:Week {iso: r.target_week})
MATCH (c:Cycle {id: r.cycle})
MERGE (f:Forecast {id: r.id})
SET f.sku = r.sku, f.cycle = r.cycle, f.target_week = r.target_week, f.horizon = r.horizon,
    f.kind = r.kind, f.value = r.value, f.p10 = r.p10, f.p90 = r.p90
MERGE (f)-[:FOR]->(p)
MERGE (f)-[:TARGETS]->(w)
MERGE (f)-[:IN_CYCLE]->(c)
