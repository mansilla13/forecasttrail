// WP8 viewer export: logged (SIMULATED, injected) Changes that AFFECT one SKU in the cycle window
// (c1, c2], with the Source each one is IN_SOURCE of. Same window as explain/change.
// Params: $sku, $c1, $c2. Returns id, kind, cycle, magnitude, description, injected, sources.
MATCH (ch:Change)-[:AFFECTS]->(:Product {sku: $sku})
WHERE ch.cycle > $c1 AND ch.cycle <= $c2
OPTIONAL MATCH (ch)-[:IN_SOURCE]->(s:Source)
RETURN ch.id AS id, ch.kind AS kind, ch.cycle AS cycle, ch.magnitude AS magnitude,
       ch.description AS description, ch.injected AS injected, collect(s.name) AS sources
ORDER BY id
