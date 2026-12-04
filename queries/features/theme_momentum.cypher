// DRAFT (WP3): graph feature for the model. Average weekly sales of sibling products
// sharing a theme, over the 4 weeks before $as_of. Exported to the training frame.
MATCH (p:Product)-[:HAS_THEME]->(:Theme)<-[:HAS_THEME]-(q:Product)-[s:SOLD]->(w:Week)
WHERE w.start >= $from AND w.start < $as_of AND q <> p
RETURN p.sku AS sku, sum(s.qty) / 4.0 AS theme_momentum
