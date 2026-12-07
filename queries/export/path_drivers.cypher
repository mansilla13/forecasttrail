// WP8 viewer export: SHAP drivers (DRIVEN_BY, log scale) of the forecasts of one SKU for one
// target week, with the Sources each driver is COMPUTED_FROM (OTHER has none).
// Params: $sku, $week. Returns forecast, driver, rank, shap, feature_value, sources.
MATCH (f:Forecast {sku: $sku, target_week: $week, kind: 'statistical'})-[d:DRIVEN_BY]->(drv:Driver)
OPTIONAL MATCH (drv)-[:COMPUTED_FROM]->(s:Source)
WITH f, d, drv, collect(s.name) AS sources
RETURN f.id AS forecast, drv.name AS driver, d.rank AS rank, d.shap AS shap,
       d.feature_value AS feature_value, sources
ORDER BY forecast, rank, driver
