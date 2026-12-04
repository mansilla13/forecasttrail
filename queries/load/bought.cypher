// WP2: (Customer)-[:BOUGHT]->(Product), one edge per customer-product pair.
// first_week = ISO week id ('2010-W09', a string that sorts chronologically) of the customer's
// first purchase of the SKU; every edge carries it (leakage rule L-a).
// qty and n_orders are WHOLE-PERIOD totals (Dec 2009 - Dec 2011), not as of any date: never use
// them for launch analogs or any feature computed at a past date (leakage).
// MERGE between matched endpoints: re-running a batch creates no duplicates.
UNWIND $rows AS r
MATCH (c:Customer {id: r.customer_id})
MATCH (p:Product {sku: r.sku})
MERGE (c)-[b:BOUGHT]->(p)
SET b.first_week = r.first_week, b.qty = r.qty, b.n_orders = r.n_orders
