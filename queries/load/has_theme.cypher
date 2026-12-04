// WP2: (Product)-[:HAS_THEME]->(Theme), whole-word keyword matches on the description.
// MERGE between matched endpoints: re-running a batch creates no duplicates.
UNWIND $rows AS r
MATCH (p:Product {sku: r.sku})
MATCH (t:Theme {name: r.theme})
MERGE (p)-[:HAS_THEME]->(t)
