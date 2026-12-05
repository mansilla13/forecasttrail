// WP4 read-back: every Planner with its persona and number of overrides.
MATCH (pl:Planner)
OPTIONAL MATCH (pl)-[:MADE]->(o:Override)
RETURN pl.name AS name, pl.persona AS persona, pl.simulated AS simulated, count(o) AS overrides
ORDER BY name
