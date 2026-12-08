// WP4: Change nodes (injected = r.injected; true for SIMULATED changes) with IN_SOURCE -> the
// Source the change touches
// (data_revision -> sales_history, price_change -> price_list, model_bump -> model).
// sku is null for a model_bump (it AFFECTS every forecast-set product, load/change_affects).
UNWIND $rows AS r
MATCH (s:Source {name: r.source})
MERGE (c:Change {id: r.id})
SET c.kind = r.kind, c.cycle = r.cycle, c.sku = r.sku, c.magnitude = r.magnitude,
    c.description = r.description, c.injected = r.injected
MERGE (c)-[:IN_SOURCE]->(s)
