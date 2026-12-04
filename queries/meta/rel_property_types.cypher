// Stored value type of every relationship property, grouped by type and key.
// Used to check that every temporal property is a Cypher DATE (graph.checks.temporal_properties).
MATCH ()-[r]->()
UNWIND keys(r) AS key
RETURN type(r) AS type, key, valueType(r[key]) AS value_type, count(*) AS n
ORDER BY type, key, value_type
