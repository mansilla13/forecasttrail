// DRAFT (WP6): analogs after the first week, from customers who bought the new product early.
MATCH (n:Product {sku: $new})<-[b:BOUGHT]-(c:Customer)-[b2:BOUGHT]->(p:Product)
WHERE b.first_week <= $launch_week_plus_1 AND p.first_sale < $launch AND b2.first_week < $launch_week
WITH p, count(DISTINCT c) AS shared_customers
MATCH (p)<-[:BOUGHT]-(buyer:Customer)
WITH p, shared_customers, count(buyer) AS p_customers
RETURN p.sku AS sku, shared_customers, toFloat(shared_customers) / p_customers AS overlap
ORDER BY overlap DESC
LIMIT $k
