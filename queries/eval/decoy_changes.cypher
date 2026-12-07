// WP5 E3a (write; SCRATCH COPY OF THE STORE ONLY, ADR-0020): decoy Changes, logged like injected
// changes (injected = true, IN_SOURCE + AFFECTS) but no-op by construction (decoy = true; sales and
// cycles untouched). Never run against the working or committed store.
UNWIND $rows AS r
MATCH (s:Source {name: r.source})
MATCH (p:Product {sku: r.sku})
MERGE (c:Change {id: r.id})
SET c.kind = r.kind, c.cycle = r.cycle, c.sku = r.sku, c.magnitude = r.magnitude,
    c.description = r.description, c.injected = true, c.decoy = true
MERGE (c)-[:IN_SOURCE]->(s)
MERGE (c)-[:AFFECTS]->(p)
