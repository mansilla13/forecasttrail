// ADR-0022: the input weeks each Driver reads (load/drivers; features.driver_reads): anchor
// ('origin' = last known week L, 'target' = target week) and inclusive offsets in weeks. Null for
// drivers that read no week a Change can alter.
MATCH (d:Driver)
RETURN d.name AS name, d.read_anchor AS read_anchor, d.read_from AS read_from,
       d.read_to AS read_to
ORDER BY name
