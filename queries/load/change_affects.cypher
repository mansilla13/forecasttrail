// WP4: (Change)-[:AFFECTS]->(Product) for SIMULATED changes: the SKU of a data_revision or
// price_change; every forecast-set product for a model_bump.
UNWIND $rows AS r
MATCH (c:Change {id: r.id})
MATCH (p:Product {sku: r.sku})
MERGE (c)-[:AFFECTS]->(p)
