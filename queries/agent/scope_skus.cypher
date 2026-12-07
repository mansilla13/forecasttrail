// WP7b list_scope: the forecast set (SKUs with statistical forecasts) with descriptions, one
// page. Params: $offset, $limit. Returns total (all forecast SKUs), skus (list of {sku,
// description} for the page, ordered by sku).
MATCH (f:Forecast {kind: 'statistical'})
WITH DISTINCT f.sku AS sku
MATCH (p:Product {sku: sku})
WITH p.sku AS sku, p.description AS description
ORDER BY sku
WITH collect({sku: sku, description: description}) AS items
RETURN size(items) AS total, items[$offset..$offset + $limit] AS skus
