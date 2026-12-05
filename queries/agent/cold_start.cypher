// WP7a agent tool cold_start_forecast: the cold-start curve of a launch product and the analogs
// behind each week (cold-start forecasts have no IN_CYCLE; identity is FOR + TARGETS + BASED_ON).
// Params: $sku. Returns one row per week: cycle (launch week ISO id), target_week, horizon
// (weeks since launch), value, p10, p90, analogs (list of {sku, description, weight, method, rank}).
MATCH (f:Forecast {sku: $sku, kind: 'cold_start'})
OPTIONAL MATCH (f)-[b:BASED_ON]->(a:Product)
WITH f, b, a
ORDER BY b.rank
WITH f, collect(CASE WHEN a IS NULL THEN NULL ELSE
       {sku: a.sku, description: a.description, weight: b.weight, method: b.method, rank: b.rank}
     END) AS analogs
RETURN f.cycle AS cycle, f.target_week AS target_week, f.horizon AS horizon,
       f.value AS value, f.p10 AS p10, f.p90 AS p90, analogs
ORDER BY horizon
