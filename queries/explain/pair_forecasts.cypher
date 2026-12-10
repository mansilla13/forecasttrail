// Explain completeness (ADR-0016 note): the two forecasts of an explained pair, one row each,
// with Forecast.value (the raw model output: exp(Cycle.base_value + sum of its stored
// DRIVEN_BY.shap), OTHER being the residual of the stored top drivers) and the names of every
// Driver it stores (horizon and OTHER included). explain/change returns the top 3 drivers by
// |delta| (horizon excluded) plus base_value; the drivers it leaves out are combined into one
// "remaining stored drivers" row whose factor is (value(c2) / value(c1)) / product of the
// returned factors (forecasttrail.explain.complete_rows), so the returned factors multiply to
// the forecast ratio. Params: $sku, $week, $c1, $c2. Returns cycle, value, drivers (sorted).
UNWIND [$c1, $c2] AS c
MATCH (f:Forecast {id: $sku + ':' + c + ':' + $week})
OPTIONAL MATCH (f)-[:DRIVEN_BY]->(d:Driver)
WITH f, d ORDER BY d.name
WITH f, collect(d.name) AS drivers
RETURN f.cycle AS cycle, f.value AS value, drivers
ORDER BY cycle
