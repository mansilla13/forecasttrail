// Fixture store: (cold-start Forecast)-[:BASED_ON {weight, method, rank}]->(analog Product).
UNWIND $rows AS r
MATCH (f:Forecast {id: r.id})
MATCH (p:Product {sku: r.analog})
MERGE (f)-[b:BASED_ON]->(p)
SET b.weight = r.weight, b.method = r.method, b.rank = r.rank
