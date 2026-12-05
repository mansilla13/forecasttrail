// WP7a agent lookup: one product by SKU (launch date and price for the analog tools).
// Params: $sku. Returns: sku, description, first_sale (DATE), launch_price, is_launch.
MATCH (p:Product {sku: $sku})
RETURN p.sku AS sku, p.description AS description, p.first_sale AS first_sale,
       p.launch_price AS launch_price, p.is_launch AS is_launch
