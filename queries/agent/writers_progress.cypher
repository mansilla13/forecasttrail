// WP7 two-writer demo/test: a shared progress counter both writers bump in every transaction
// (a deliberate hot node: forces write-write conflicts, and a lost update would show as
// commits != committed transactions). Params: $run. Returns: commits.
// Create the WriterRun node before the writers start: WriterRun has no uniqueness constraint,
// and two concurrent MERGEs of a missing node both create it (seen through relate serve 1.5.0).
MERGE (r:WriterRun {id: $run})
SET r.commits = coalesce(r.commits, 0) + 1
RETURN r.commits AS commits
