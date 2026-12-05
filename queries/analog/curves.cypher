// WP6: launch curves. Weekly SOLD qty of each product in $skus for the weeks that start before
// its curve_complete (first_sale + 8 weeks). The caller keeps weeks 1-8 since the launch week
// (week 1 = ISO week of first_sale). For an analog these weeks are all complete before the new
// product's launch (L-b); a new product's own curve is used only to score forecasts, and its
// week 1 only for week-1 rescaling. Weeks with no SOLD edge are zero-sales weeks.
MATCH (p:Product)-[s:SOLD]->(w:Week)
WHERE p.sku IN $skus AND w.start < p.curve_complete
RETURN p.sku AS sku, p.first_sale AS first_sale, w.iso AS week_iso, w.start AS week_start,
       s.qty AS qty
ORDER BY sku, week_iso
