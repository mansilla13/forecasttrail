// WP8 lean export (write): remove one property from every relationship of type $owner. Runs only
// on a scratch clone of the working store inside `ft export` (settings [export] drop_properties).
// Params: $owner (relationship type), $key. Returns none.
MATCH ()-[r:$($owner)]->()
SET r[$key] = null
