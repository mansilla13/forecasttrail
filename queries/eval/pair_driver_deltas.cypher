// WP5.3 E3a (ADR-0022, read-week decoy sampling): for every forecast pair of the c1 -> c2
// transition (REVISES, consecutive cycles), the delta shap(c2) - shap(c1) of each driver that
// reads input weeks (Driver.read_anchor set), over the union of both forecasts' stored drivers
// (a driver missing from one top-k counts 0 there), as in explain/change.
MATCH (f2:Forecast {cycle: $c2})-[:REVISES]->(f1:Forecast {cycle: $c1})
UNWIND [f1, f2] AS f
MATCH (f)-[:DRIVEN_BY]->(drv:Driver)
WHERE drv.read_anchor IS NOT NULL
WITH DISTINCT f1, f2, drv
OPTIONAL MATCH (f2)-[d2:DRIVEN_BY]->(drv)
OPTIONAL MATCH (f1)-[d1:DRIVEN_BY]->(drv)
RETURN f2.sku AS sku, f2.target_week AS week, drv.name AS driver,
       coalesce(d2.shap, 0.0) - coalesce(d1.shap, 0.0) AS delta
ORDER BY sku, week, driver
