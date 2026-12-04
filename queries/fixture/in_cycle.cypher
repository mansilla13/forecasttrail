// Fixture store: (statistical Forecast)-[:IN_CYCLE]->(Cycle {id: f.cycle}). Rows list only
// statistical forecasts; cold-start forecasts never get IN_CYCLE.
UNWIND $rows AS r
MATCH (f:Forecast {id: r.id})
MATCH (c:Cycle {id: f.cycle})
MERGE (f)-[:IN_CYCLE]->(c)
