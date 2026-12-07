// WP8 viewer export: units SOLD of one SKU in the given ISO weeks (weeks without sales are absent).
// Params: $sku, $week_ids (list of ISO week ids). Returns week, qty.
MATCH (:Product {sku: $sku})-[s:SOLD]->(w:Week)
WHERE w.iso IN $week_ids
RETURN w.iso AS week, s.qty AS qty
ORDER BY week
