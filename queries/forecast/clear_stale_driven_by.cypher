// WP3/WP4: remove the DRIVEN_BY edges of a forecast whose driver is no longer in its new top-k +
// OTHER ($rows: id, drivers). Runs in its own transaction before load/driven_by: in relate-db
// 1.5.0, DELETE then MERGE of the same edges in one transaction took ~115 s per cycle (0.2 s as
// two transactions). An unchanged top-k deletes nothing; load/driven_by then SETs the values.
UNWIND $rows AS r
MATCH (:Forecast {id: r.id})-[x:DRIVEN_BY]->(d:Driver)
WHERE NOT d.name IN r.drivers
DELETE x
