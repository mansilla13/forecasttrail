// DRAFT (WP6): analogs for a new product at launch (no sales yet).
// Vector search over descriptions, restricted to products launched before $launch
// (first_sale is declared in the vector index WITH [...], so the range filter works),
// then re-ranked by shared themes and price-band distance.
MATCH (n:Product {sku: $new})
MATCH (p:Product)
SEARCH p IN (VECTOR INDEX product_desc FOR n.desc_emb WHERE p.first_sale < $launch LIMIT 50) SCORE AS sim
OPTIONAL MATCH (p)-[:HAS_THEME]->(t:Theme)<-[:HAS_THEME]-(n)
WITH p, n, sim, count(t) AS shared_themes
RETURN p.sku AS sku, p.description AS description, sim, shared_themes,
       sim + $w_theme * shared_themes - $w_price * abs(p.price_band - n.price_band) AS score
ORDER BY score DESC
LIMIT $k
