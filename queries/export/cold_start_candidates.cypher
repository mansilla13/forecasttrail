// WP8 viewer export: launch products with cold-start forecasts, largest forecast launch curve
// first (a readable demo example). Params: $limit. Returns sku, description, launch_week, weeks,
// total, analogs (distinct BASED_ON analog products over the curve).
MATCH (f:Forecast {kind: 'cold_start'})-[:FOR]->(p:Product)
WITH p, f.cycle AS launch_week, count(f) AS weeks, sum(f.value) AS total
ORDER BY total DESC, p.sku
LIMIT $limit
MATCH (f:Forecast {kind: 'cold_start'})-[:FOR]->(p)
OPTIONAL MATCH (f)-[:BASED_ON]->(a:Product)
RETURN p.sku AS sku, p.description AS description, launch_week, weeks, total,
       count(DISTINCT a) AS analogs
ORDER BY total DESC, sku
