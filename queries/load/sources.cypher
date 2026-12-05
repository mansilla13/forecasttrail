// WP3: Source nodes (static data lineage of the model's features).
UNWIND $rows AS r
MERGE (:Source {name: r.name})
