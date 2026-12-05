// WP6: (cold-start Forecast)-[:BASED_ON {weight, method, rank}]->(analog Product).
// weight = the analog's normalized weight in the forecast curve, method 'day0' | 'week1',
// rank 1 = strongest analog. MERGE between matched endpoints (idempotent).
UNWIND $rows AS r
MATCH (f:Forecast {id: r.id})
MATCH (p:Product {sku: r.analog})
MERGE (f)-[b:BASED_ON]->(p)
SET b.weight = r.weight, b.method = r.method, b.rank = r.rank
