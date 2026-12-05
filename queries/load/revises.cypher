// WP3: (newer Forecast)-[:REVISES {delta}]->(same SKU and target week, previous cycle).
// delta = newer.value - older.value, in units.
UNWIND $rows AS r
MATCH (f2:Forecast {id: r.id})
MATCH (f1:Forecast {id: r.previous_id})
MERGE (f2)-[v:REVISES]->(f1)
SET v.delta = r.delta
