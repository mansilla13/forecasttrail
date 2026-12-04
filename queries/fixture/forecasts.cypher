// Fixture store (tests/fixtures): Forecast nodes (plan §3 contract) with FOR and TARGETS.
// IN_CYCLE is written separately (fixture/in_cycle), for statistical forecasts only.
UNWIND $rows AS r
MATCH (p:Product {sku: r.sku})
MATCH (w:Week {iso: r.target_week})
MERGE (f:Forecast {id: r.id})
SET f.sku = r.sku, f.cycle = r.cycle, f.target_week = r.target_week, f.horizon = r.horizon,
    f.kind = r.kind, f.value = r.value, f.p10 = r.p10, f.p90 = r.p90
MERGE (f)-[:FOR]->(p)
MERGE (f)-[:TARGETS]->(w)
