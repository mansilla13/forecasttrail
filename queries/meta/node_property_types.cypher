// Stored value type of every node property, grouped by label and key (e.g. 'DATE NOT NULL').
// Used to check that every temporal property is a Cypher DATE (graph.checks.temporal_properties).
MATCH (n)
UNWIND labels(n) AS label
UNWIND keys(n) AS key
RETURN label, key, valueType(n[key]) AS value_type, count(*) AS n
ORDER BY label, key, value_type
