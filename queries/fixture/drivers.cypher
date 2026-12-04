// Fixture store: Driver nodes and their static lineage (COMPUTED_FROM, none for OTHER).
UNWIND $rows AS r
MERGE (d:Driver {name: r.name})
WITH d, r
UNWIND r.sources AS source
MATCH (s:Source {name: source})
MERGE (d)-[:COMPUTED_FROM]->(s)
