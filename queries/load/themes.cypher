// WP2: Theme nodes from the curated keyword list (paths.themes_file). Idempotent MERGE.
UNWIND $rows AS r
MERGE (t:Theme {name: r.name})
SET t.keywords = r.keywords
