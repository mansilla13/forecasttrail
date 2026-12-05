// WP3 check: per statistical forecast, the stored pieces of the SHAP identity
// Cycle.base_value + sum(DRIVEN_BY.shap) = log(Forecast.value), plus edge counts.
MATCH (f:Forecast {kind: 'statistical'})-[:IN_CYCLE]->(c:Cycle)
MATCH (f)-[x:DRIVEN_BY]->(:Driver)
RETURN f.id AS id, f.cycle AS cycle, f.value AS value, c.base_value AS base_value,
       sum(x.shap) AS shap_sum, count(x) AS n_drivers
