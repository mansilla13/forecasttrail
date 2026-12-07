// ADR-0023: (Change)-[:MOVED {effect}]->(Forecast), the counterfactual effect of an injected change
// on a forecast of its booking cycle (ADR-0020's definition, forecast.counterfactual.cycle_effects:
// effect = (value - value_cf) / value). Written by the simulation step only where the effect is
// nonzero. Explanation-time fact: no features/ or forecast/ query reads it (tested).
// Rows: id (Change.id), forecast (Forecast.id), effect.
UNWIND $rows AS r
MATCH (c:Change {id: r.id})
MATCH (f:Forecast {id: r.forecast})
MERGE (c)-[m:MOVED]->(f)
SET m.effect = r.effect
