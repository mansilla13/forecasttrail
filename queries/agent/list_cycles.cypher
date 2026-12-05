// WP7a agent tool list_cycles: every planning cycle, oldest first.
// Returns: cycle, as_of (DATE), model_version.
MATCH (c:Cycle)
RETURN c.id AS cycle, c.as_of AS as_of, c.model_version AS model_version
ORDER BY cycle
