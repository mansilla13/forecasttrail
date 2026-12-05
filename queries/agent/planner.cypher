// WP7a override agent: one planner and its (simulated) persona. Params: $planner.
// Returns: planner, persona.
MATCH (p:Planner {name: $planner})
RETURN p.name AS planner, p.persona AS persona
