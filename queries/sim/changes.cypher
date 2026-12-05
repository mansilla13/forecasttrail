// WP4 read-back: every Change with its sources and number of AFFECTS edges.
MATCH (c:Change)
OPTIONAL MATCH (c)-[:IN_SOURCE]->(s:Source)
WITH c, collect(s.name) AS sources
OPTIONAL MATCH (c)-[:AFFECTS]->(p:Product)
RETURN c.id AS id, c.kind AS kind, c.cycle AS cycle, c.sku AS sku, c.magnitude AS magnitude,
       c.description AS description, c.injected AS injected, sources, count(p) AS affects
ORDER BY id
