// WP2: Customer nodes (anonymized source IDs, kept as strings as in the parquet). Idempotent MERGE.
UNWIND $rows AS r
MERGE (c:Customer {id: r.id})
SET c.country = r.country
