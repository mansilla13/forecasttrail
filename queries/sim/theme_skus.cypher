// WP4: the SKUs among $skus that have theme $theme (HAS_THEME).
MATCH (p:Product)-[:HAS_THEME]->(:Theme {name: $theme})
WHERE p.sku IN $skus
RETURN p.sku AS sku
ORDER BY sku
