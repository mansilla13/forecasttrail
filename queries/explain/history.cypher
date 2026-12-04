// DRAFT (WP5): the revision chain of one forecast across cycles, newest first.
MATCH (f:Forecast {sku: $sku, target_week: $week})
RETURN f.cycle AS cycle, f.value AS value, f.p10 AS p10, f.p90 AS p90
ORDER BY cycle DESC
