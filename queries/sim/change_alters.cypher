// ADR-0022: every (Change)-[:ALTERS]->(Week) edge with the SKU the change AFFECTS (read-back of
// load/change_alters; gate G2 and its golden). A model_bump has no ALTERS edge.
MATCH (c:Change)-[a:ALTERS]->(w:Week)
OPTIONAL MATCH (c)-[:AFFECTS]->(p:Product)
RETURN c.id AS id, c.kind AS kind, p.sku AS sku, w.iso AS week, a.delta AS delta
ORDER BY id, week
