// Fixture store: (Forecast)-[:DRIVEN_BY {shap (log scale), feature_value, rank}]->(Driver).
UNWIND $rows AS r
MATCH (f:Forecast {id: r.id})
MATCH (d:Driver {name: r.driver})
MERGE (f)-[x:DRIVEN_BY]->(d)
SET x.shap = r.shap, x.feature_value = r.feature_value, x.rank = r.rank
