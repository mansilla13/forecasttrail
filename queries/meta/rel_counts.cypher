// Relationship counts by type. Used by golden count checks (queries/golden/base_counts.json).
MATCH ()-[r]->()
RETURN type(r) AS type, count(*) AS n
ORDER BY type
