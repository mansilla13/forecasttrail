# queries/

Every question ForecastTrail asks the graph, as plain Cypher files. The Python code loads them
by name and never builds Cypher from strings, so this is where to read the graph logic. Start with
`explain/change.cypher` (why a forecast moved) and `fva/by_planner.cypher` (did overrides help).

One Cypher query per `.cypher` file, always parameterized (`$name`). Loaded by name with
`forecasttrail.graph.run_query(conn, "explain/change", params)`.

| Folder | Purpose | Work package |
| --- | --- | --- |
| `schema/` | Constraints and indexes (idempotent) | WP0/WP2 |
| `meta/` | Counts and health checks | WP0 |
| `features/` | Graph features fed to the model | WP3 |
| `explain/` | Why a forecast changed (source-level `change`, week-level `change_lineage`, ADR-0022); revision history | WP5 |
| `fva/` | Forecast value added of overrides | WP5 |
| `forecast/` | Cycle bookkeeping: driver rewrite, additivity and IN_CYCLE checks, summaries | WP3 |
| `sim/` | Simulated changes, planners and overrides: clears, reads and checks | WP4 |
| `analog/` | Day-0 and week-1 analog search | WP6 |
| `agent/` | Agent tool reads, `record_override` and the two-writer workload write | WP7a |
| `eval/` | E3a decoy changes, written only into a scratch copy of the store (ADR-0020); per-pair driver deltas for the read-week decoys (ADR-0022); stored p10-p90 intervals for E1 coverage | WP5 |
| `export/` | Viewer JSON subgraphs (`ft export-json`): demo picks, path parts, actuals | WP8 |
| `fixture/` | Forecast/cause-layer loads for the test fixture graph (`tests/fixtures/trail.py`) only | SEAM |
| `golden/` | Expected outputs (JSON) checked in CI against the committed store | WP5+ |

Files marked `DRAFT` come from the design doc and must be verified with `EXPLAIN`/`PROFILE`
on the real graph before they get a golden test.

Relate notes (relate-db 1.5.0):
- `SEARCH ... WHERE` filters only on properties declared in the vector index `WITH [...]`,
  and only with equality or ranges joined by `AND`.
- Build vectors in Cypher: `vector($list, 384, FLOAT32)`.
