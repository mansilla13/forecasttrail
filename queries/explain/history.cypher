// WP5: the revision chain of one statistical forecast across cycles, newest first.
// Cold-start forecasts (kind 'cold_start') are not part of a revision chain and are excluded.
// Anchored on the Product (unique sku) and its FOR edges: 49 db hits vs 14,400 for the
// Forecast(sku) index seek on the track-A store (PROFILE, docs/progress-wp5.md).
MATCH (:Product {sku: $sku})<-[:FOR]-(f:Forecast)
WHERE f.target_week = $week AND f.kind = 'statistical'
RETURN f.cycle AS cycle, f.value AS value, f.p10 AS p10, f.p90 AS p90
ORDER BY cycle DESC
