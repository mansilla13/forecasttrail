// WP6: launch metadata and theme names for the products in $skus (new products and analogs).
MATCH (p:Product)
WHERE p.sku IN $skus
OPTIONAL MATCH (p)-[:HAS_THEME]->(t:Theme)
WITH p, t ORDER BY t.name
RETURN p.sku AS sku, p.first_sale AS first_sale, p.curve_complete AS curve_complete,
       p.launch_price AS launch_price, collect(t.name) AS themes
ORDER BY sku
