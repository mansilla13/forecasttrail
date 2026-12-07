// WP7b list_scope: launch products (Product.is_launch) whose first sale is in [$from, $to]
// (the validation or test launch window, settings [scope]), one page. Params: $from, $to
// (DATE), $offset, $limit. Returns total, launches (list of {sku, description, first_sale,
// cold_start: true when it has a cold-start forecast}).
MATCH (p:Product)
WHERE p.first_sale >= $from AND p.first_sale <= $to AND p.is_launch = true
OPTIONAL MATCH (p)<-[:FOR]-(f:Forecast {kind: 'cold_start'})
WITH p.sku AS sku, p.description AS description, p.first_sale AS first_sale,
     count(f) > 0 AS cold_start
ORDER BY sku
WITH collect({sku: sku, description: description, first_sale: first_sale,
              cold_start: cold_start}) AS items
RETURN size(items) AS total, items[$offset..$offset + $limit] AS launches
