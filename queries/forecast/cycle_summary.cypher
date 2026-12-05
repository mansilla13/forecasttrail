// WP3 check: per Cycle, its statistical forecasts and their outgoing REVISES edges.
MATCH (c:Cycle)
OPTIONAL MATCH (f:Forecast {kind: 'statistical'})-[:IN_CYCLE]->(c)
OPTIONAL MATCH (f)-[v:REVISES]->(:Forecast)
RETURN c.id AS cycle, c.as_of AS as_of, c.model_version AS model_version,
       c.base_value AS base_value, count(DISTINCT f) AS forecasts, count(v) AS revises
ORDER BY cycle
