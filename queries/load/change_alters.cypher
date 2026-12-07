// ADR-0022: (Change)-[:ALTERS {delta}]->(Week), the input weeks a change altered, from a diff of
// the feature input matrices with and without the change (sim.lineage.change_alters); delta in
// units (qty) or currency (price). Written by the simulation step for injected changes and, in
// E3a's scratch copy only, for decoys. Explanation-time fact: no features/ or forecast/ query
// reads it (tested). Rows: id, week, delta.
UNWIND $rows AS r
MATCH (c:Change {id: r.id})
MATCH (w:Week {iso: r.week})
MERGE (c)-[a:ALTERS]->(w)
SET a.delta = r.delta
