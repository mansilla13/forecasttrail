// WP3: (Forecast)-[:DRIVEN_BY {shap, feature_value, rank}]->(Driver): top-k SHAP contributions
// by |shap| (rank 1..k) plus OTHER (rank k+1, feature_value null) = sum of the rest. shap is on
// the log scale: Cycle.base_value + sum(shap) = log(Forecast.value).
UNWIND $rows AS r
MATCH (f:Forecast {id: r.id})
MATCH (d:Driver {name: r.driver})
MERGE (f)-[x:DRIVEN_BY]->(d)
SET x.shap = r.shap, x.feature_value = r.feature_value, x.rank = r.rank
