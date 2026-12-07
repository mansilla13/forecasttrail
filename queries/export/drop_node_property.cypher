// WP8 lean export (write): remove one property from every node with label $owner. Runs only on a
// scratch clone of the working store inside `ft export` (settings [export] drop_properties).
// Params: $owner (label), $key. Returns none.
MATCH (n:$($owner))
SET n[$key] = null
