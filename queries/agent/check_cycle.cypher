// WP7b writers invariant for one cycle: its statistical forecasts and how many revise more
// than one earlier forecast (must be 0). Params: $cycle. Returns forecasts, revises, bad.
MATCH (f:Forecast {cycle: $cycle, kind: 'statistical'})
OPTIONAL MATCH (f)-[r:REVISES]->(:Forecast)
WITH f, count(r) AS k
RETURN count(f) AS forecasts, sum(k) AS revises, sum(CASE WHEN k > 1 THEN 1 ELSE 0 END) AS bad
