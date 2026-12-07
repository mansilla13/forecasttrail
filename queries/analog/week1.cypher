// WP6: analogs after the first week, from customers who bought the new product in its launch week.
// $launch_week is the new product's launch week ISO id ('2011-W09'; ISO id strings compare
// chronologically), $launch its launch date (DATE, = first_sale).
// Leakage rule L-a: only BOUGHT edges with first_week < $launch_week count on the analog side,
// both for shared customers and for the analog's customer total (p_customers); the new product's
// own customers are those of its launch week (first_week = $launch_week, the observed week 1;
// owner decision 2026-12-05: no $launch_week_plus_1, week-2 buyers are never read).
// Leakage rule L-b: an analog is eligible only if its whole 8-week curve was known at launch
// (curve_complete <= $launch). Never uses BOUGHT.qty / n_orders (whole-period totals).
// overlap = shared / p_customers (design doc); cosine = shared / sqrt(p_customers * n_early)
// (n_early = the new product's launch-week customers) damps 1-customer analogs; rows are ranked
// by cosine. This customer cosine is a plain ratio in [0, 1] (0 = no shared customer), not the
// (1 + cos) / 2 vector SEARCH score of analog/day0.
MATCH (n:Product {sku: $new})<-[b:BOUGHT]-(c:Customer)
WHERE b.first_week = $launch_week
WITH n, collect(c) AS early
WITH n, early, size(early) AS n_early
UNWIND early AS c
MATCH (c)-[b2:BOUGHT]->(p:Product)
WHERE b2.first_week < $launch_week AND p.curve_complete <= $launch AND p <> n
WITH p, n_early, count(DISTINCT c) AS shared_customers
MATCH (p)<-[b3:BOUGHT]-(:Customer)
WHERE b3.first_week < $launch_week
WITH p, n_early, shared_customers, count(b3) AS p_customers
RETURN p.sku AS sku, p.description AS description, shared_customers, p_customers,
       toFloat(shared_customers) / p_customers AS overlap,
       toFloat(shared_customers) / sqrt(toFloat(p_customers) * n_early) AS cosine
ORDER BY cosine DESC, sku
LIMIT $k
