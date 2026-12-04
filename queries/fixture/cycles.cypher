// Fixture store (tests/fixtures): Cycle nodes. base_value = SHAP base value (log scale).
UNWIND $rows AS r
MERGE (c:Cycle {id: r.id})
SET c.as_of = date(r.as_of), c.model_version = r.model_version, c.base_value = r.base_value
