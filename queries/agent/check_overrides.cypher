// WP7b writers invariant: every Override has exactly one ADJUSTS and one MADE edge.
// Params: none. Returns overrides, bad (overrides with another number of either edge).
MATCH (o:Override)
OPTIONAL MATCH (o)-[a:ADJUSTS]->(:Forecast)
WITH o, count(a) AS adjusts
OPTIONAL MATCH (:Planner)-[m:MADE]->(o)
WITH o, adjusts, count(m) AS made
RETURN count(o) AS overrides,
       sum(CASE WHEN adjusts <> 1 OR made <> 1 THEN 1 ELSE 0 END) AS bad
