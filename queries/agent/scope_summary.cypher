// WP7b list_scope / out-of-scope messages: the size of the planning scope in one row.
// Params: none. Returns cycles, first_cycle, last_cycle, skus (forecast set = SKUs with
// statistical forecasts), first_week, last_week (statistical target weeks), horizons (sorted).
MATCH (c:Cycle)
WITH count(c) AS cycles, min(c.id) AS first_cycle, max(c.id) AS last_cycle
OPTIONAL MATCH (f:Forecast {kind: 'statistical'})
WITH cycles, first_cycle, last_cycle, count(DISTINCT f.sku) AS skus,
     min(f.target_week) AS first_week, max(f.target_week) AS last_week,
     collect(DISTINCT f.horizon) AS hs
UNWIND (CASE WHEN size(hs) = 0 THEN [null] ELSE hs END) AS h
WITH cycles, first_cycle, last_cycle, skus, first_week, last_week, h
ORDER BY h
RETURN cycles, first_cycle, last_cycle, skus, first_week, last_week,
       [x IN collect(h) WHERE x IS NOT NULL] AS horizons
