// Fixture store: (newer Forecast)-[:REVISES {delta}]->(same SKU and target week, previous cycle).
UNWIND $rows AS r
MATCH (f2:Forecast {id: r.id})
MATCH (f1:Forecast {id: r.previous_id})
MERGE (f2)-[v:REVISES]->(f1)
SET v.delta = r.delta
