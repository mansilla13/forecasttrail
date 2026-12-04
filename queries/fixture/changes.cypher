// Fixture store: Change nodes with IN_SOURCE and AFFECTS (r.skus lists the affected products).
UNWIND $rows AS r
MATCH (s:Source {name: r.source})
MERGE (c:Change {id: r.id})
SET c.kind = r.kind, c.cycle = r.cycle, c.description = r.description, c.injected = r.injected
MERGE (c)-[:IN_SOURCE]->(s)
WITH c, r
UNWIND r.skus AS sku
MATCH (p:Product {sku: sku})
MERGE (c)-[:AFFECTS]->(p)
