// WP3: Driver nodes (one per model feature, plus OTHER) and their static lineage
// (Driver)-[:COMPUTED_FROM]->(Source). r.sources may be empty (OTHER has no lineage, ADR-0007).
// ADR-0022: read_anchor ('origin' | 'target'), read_from, read_to = the input weeks the driver
// reads (offsets in weeks, inclusive; features.driver_reads). Null for drivers that read no week
// a Change can alter (calendar, horizon, OTHER, sku_age, theme_momentum): SET null removes them.
UNWIND $rows AS r
MERGE (d:Driver {name: r.name})
SET d.read_anchor = r.read_anchor, d.read_from = r.read_from, d.read_to = r.read_to
WITH d, r
UNWIND r.sources AS source
MATCH (s:Source {name: source})
MERGE (d)-[:COMPUTED_FROM]->(s)
