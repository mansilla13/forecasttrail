// WP6: the theme-average baseline's pool: every product whose whole 8-week curve was known at
// $launch (curve_complete <= $launch, leakage rule L-b), with its theme names.
MATCH (p:Product)
WHERE p.curve_complete <= $launch
OPTIONAL MATCH (p)-[:HAS_THEME]->(t:Theme)
WITH p, t ORDER BY t.name
RETURN p.sku AS sku, p.first_sale AS first_sale, p.curve_complete AS curve_complete,
       p.launch_price AS launch_price, collect(t.name) AS themes
ORDER BY sku
