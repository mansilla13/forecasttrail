// WP3: Cycle nodes. as_of = Sunday before the cycle week (DATE); base_value = SHAP base value of
// the cycle's model on the log scale (one model per cycle, horizon as a feature; ADR-0007).
UNWIND $rows AS r
MERGE (c:Cycle {id: r.id})
SET c.as_of = date(r.as_of), c.model_version = r.model_version, c.base_value = r.base_value
