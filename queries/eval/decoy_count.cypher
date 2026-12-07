// WP5 E3a (ADR-0020): number of decoy Changes. 0 in every store except E3a's scratch copy.
MATCH (c:Change)
WHERE c.decoy = true
RETURN count(c) AS n
