// Node and relationship counts by label/type. Used by `ft doctor` and tests.
MATCH (n)
UNWIND labels(n) AS label
RETURN label, count(*) AS n
ORDER BY label
