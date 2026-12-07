// WP6: analogs for a new product at launch (no sales yet).
// Vector search over descriptions, restricted to products whose whole 8-week curve was known
// at $launch (curve_complete <= $launch, leakage rule L-b; declared in the vector index WITH [...],
// so the range filter works inside SEARCH; it also excludes the new product itself),
// then re-ranked by shared themes and log launch-price distance (ADR-0005).
// Score scale: Relate's cosine SEARCH score `sim` is (1 + cos) / 2 in [0, 1]; orthogonal
// descriptions score 0.5, not 0. The ranking score below keeps `sim` (w_theme, w_price are tuned
// on this scale; ADR-0005 "Score scale"); curve weights use the raw cosine 2 * score - 1 clipped
// at 0 (forecasttrail.analog.method.cosine_weight).
// $launch is a DATE (Python datetime.date): the new product's first_sale.
// price_dist is returned so callers can re-rank the same pool for other weights (tuning);
// score = sim + $w_theme * shared_themes - $w_price * price_dist exactly. Call with $k = 50
// (the SEARCH limit) to get the whole candidate pool. The literal LIMIT 50 is coupled to
// config.DAY0_SEARCH_LIMIT (settings analog.day0_pool and every k must not exceed it; checked
// in config.py and tests/test_analog.py); it stays literal so the §3 params are unchanged.
MATCH (n:Product {sku: $new})
MATCH (p:Product)
SEARCH p IN (VECTOR INDEX product_desc FOR n.desc_emb WHERE p.curve_complete <= $launch LIMIT 50) SCORE AS sim
OPTIONAL MATCH (p)-[:HAS_THEME]->(t:Theme)<-[:HAS_THEME]-(n)
WITH p, n, sim, count(t) AS shared_themes, abs(log(p.launch_price / n.launch_price)) AS price_dist
RETURN p.sku AS sku, p.description AS description, sim, shared_themes, price_dist,
       sim + $w_theme * shared_themes - $w_price * price_dist AS score
ORDER BY score DESC, sku
LIMIT $k
