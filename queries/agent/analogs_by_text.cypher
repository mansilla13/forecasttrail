// WP7a agent tool find_analogs(description=...): day-0 analogs for a product that is not in the
// graph yet, from an embedded free-text description. Same columns as analog/day0, minus the
// price term (an unlisted product has no launch price). Eligibility as in analog/day0: the whole
// curve was known at $launch (curve_complete <= $launch, leakage rule L-b).
// Params: $emb (list of floats), $dims, $launch (DATE), $themes (theme names matched in the
// description), $w_theme, $k. Returns: sku, description, sim, shared_themes, score.
MATCH (p:Product)
SEARCH p IN (VECTOR INDEX product_desc FOR vector($emb, $dims, FLOAT32) WHERE p.curve_complete <= $launch LIMIT 50) SCORE AS sim
OPTIONAL MATCH (p)-[:HAS_THEME]->(t:Theme)
  WHERE t.name IN $themes
WITH p, sim, count(t) AS shared_themes
RETURN p.sku AS sku, p.description AS description, sim, shared_themes,
       sim + $w_theme * shared_themes AS score
ORDER BY score DESC
LIMIT $k
