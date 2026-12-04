// WP2: (Product)-[:SOLD]->(Week) actuals. Rows come only from weekly_sales with qty > 0
// (the parquet is a dense grid with zero weeks; the loader filters them out).
// price = quantity-weighted median unit price of that week. MERGE between matched endpoints.
UNWIND $rows AS r
MATCH (p:Product {sku: r.sku})
MATCH (w:Week {iso: r.week_iso})
MERGE (p)-[s:SOLD]->(w)
SET s.qty = r.qty, s.revenue = r.revenue, s.price = r.price
