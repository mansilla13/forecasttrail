// WP2: description embeddings (fastembed, settings.embeddings) on existing Product nodes.
// SET is idempotent; the vector is built in Cypher (no Python constructor).
UNWIND $rows AS r
MATCH (p:Product {sku: r.sku})
SET p.desc_emb = vector(r.emb, $dims, FLOAT32)
