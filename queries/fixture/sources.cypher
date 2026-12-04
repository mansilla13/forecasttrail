// Fixture store: Source nodes.
UNWIND $rows AS r
MERGE (:Source {name: r.name})
