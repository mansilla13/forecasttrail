// WP7b scope check for one SKU (clear messages for out-of-scope inputs). Params: $sku.
// Returns known (Product exists), description, statistical (number of its statistical
// forecasts), cold_start (number of its cold-start forecasts).
OPTIONAL MATCH (p:Product {sku: $sku})
OPTIONAL MATCH (f:Forecast {sku: $sku})
RETURN p IS NOT NULL AS known, p.description AS description,
       sum(CASE WHEN f.kind = 'statistical' THEN 1 ELSE 0 END) AS statistical,
       sum(CASE WHEN f.kind = 'cold_start' THEN 1 ELSE 0 END) AS cold_start
