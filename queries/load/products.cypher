// WP2: Product nodes, one row per SKU (data/processed/products.parquet).
// Idempotent: MERGE on the unique key, then SET. Dates go through date() so they are stored as
// Cypher DATE, never LOCAL DATETIME (a DATE $launch would silently match nothing otherwise).
// launch_price > 0 and curve_complete = first_sale + 8 weeks (leakage rule L-b) come from WP1.1.
UNWIND $rows AS r
MERGE (p:Product {sku: r.sku})
SET p.description = r.description,
    p.price_band = r.price_band,
    p.launch_price = r.launch_price,
    p.first_sale = date(r.first_sale),
    p.curve_complete = date(r.curve_complete),
    p.is_launch = r.is_launch
