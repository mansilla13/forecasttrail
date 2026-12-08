// ADR-0022 lineage for the explain_change presentation (reads_changed_weeks): each Change that
// AFFECTS $sku with $c1 < Change.cycle <= $c2 (explain/change's window), with the weeks it ALTERS
// (empty for a model_bump) and the explained forecast's (cycle $c2, target $week) horizon. The
// tool intersects the weeks with each Driver's read window (explain/driver_reads,
// features.DriverReads.contains): the week test of explain/change_lineage, without its
// |delta| > $eps materiality floor.
MATCH (f2:Forecast {id: $sku + ':' + $c2 + ':' + $week})
MATCH (ch:Change)-[:AFFECTS]->(:Product {sku: $sku})
WHERE ch.cycle > $c1 AND ch.cycle <= $c2
OPTIONAL MATCH (ch)-[:ALTERS]->(w:Week)
WITH ch, f2, w ORDER BY w.iso
RETURN ch.description AS description, f2.horizon AS horizon, collect(w.iso) AS weeks
ORDER BY description
