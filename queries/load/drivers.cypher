// WP3: Driver nodes (one per model feature, plus OTHER) and their static lineage
// (Driver)-[:COMPUTED_FROM]->(Source). r.sources may be empty (OTHER has no lineage, ADR-0007).
UNWIND $rows AS r
MERGE (d:Driver {name: r.name})
WITH d, r
UNWIND r.sources AS source
MATCH (s:Source {name: source})
MERGE (d)-[:COMPUTED_FROM]->(s)
