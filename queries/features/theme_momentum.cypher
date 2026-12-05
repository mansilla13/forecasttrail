// WP3: graph feature for the model. theme_momentum of each product in $skus = average weekly
// units sold by its theme siblings (other products sharing >= 1 theme, each sibling counted once
// even when it shares several themes) over the weeks with $from <= start < $as_of.
// Called once per forecast origin: $as_of = the Sunday ending the origin week, $from = the
// Monday $weeks weeks earlier, so only weeks fully known at the origin count (no leakage).
// Products without a theme sibling return no row (the feature is null for them).
MATCH (p:Product)-[:HAS_THEME]->(:Theme)<-[:HAS_THEME]-(q:Product)
WHERE p.sku IN $skus AND q <> p
WITH DISTINCT p, q
MATCH (q)-[s:SOLD]->(w:Week)
WHERE w.start >= $from AND w.start < $as_of
RETURN p.sku AS sku, toFloat(sum(s.qty)) / $weeks AS theme_momentum
