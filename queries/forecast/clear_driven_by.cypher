// WP3: remove the DRIVEN_BY edges of the forecasts in $ids before their drivers are rewritten
// (a re-run may pick a different top 5; MERGE alone would leave stale edges). Runs in the same
// transaction as load/driven_by. Lives here, not in load/, because it takes $ids, not $rows.
UNWIND $ids AS id
MATCH (:Forecast {id: id})-[x:DRIVEN_BY]->(:Driver)
DELETE x
