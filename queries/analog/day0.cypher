// DRAFT (WP6): analogs for a new product at launch (no sales yet).
// Vector search over descriptions, restricted to products whose whole 8-week curve was known
// at $launch (curve_complete <= $launch, leakage rule L-b; declared in the vector index WITH [...],
// so the range filter works inside SEARCH; it also excludes the new product itself),
// then re-ranked by shared themes and log launch-price distance (ADR-0005).
MATCH (n:Product {sku: $new})
MATCH (p:Product)
SEARCH p IN (VECTOR INDEX product_desc FOR n.desc_emb WHERE p.curve_complete <= $launch LIMIT 50) SCORE AS sim
OPTIONAL MATCH (p)-[:HAS_THEME]->(t:Theme)<-[:HAS_THEME]-(n)
WITH p, n, sim, count(t) AS shared_themes
RETURN p.sku AS sku, p.description AS description, sim, shared_themes,
       sim + $w_theme * shared_themes - $w_price * abs(log(p.launch_price / n.launch_price)) AS score
ORDER BY score DESC
LIMIT $k
