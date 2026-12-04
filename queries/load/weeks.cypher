// WP2: Week nodes (ISO week, Monday start). start is stored as Cypher DATE via date().
UNWIND $rows AS r
MERGE (w:Week {iso: r.iso})
SET w.start = date(r.start)
