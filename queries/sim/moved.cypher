// ADR-0023: read-back of every (Change)-[:MOVED {effect}]->(Forecast) edge (tests, build check).
MATCH (c:Change)-[m:MOVED]->(f:Forecast)
RETURN c.id AS id, c.kind AS kind, f.id AS forecast, f.sku AS sku, f.cycle AS cycle,
       f.target_week AS target_week, m.effect AS effect
ORDER BY id, forecast
