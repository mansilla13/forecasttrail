# Track D progress (WP8 part 1: store, export, viewer JSON)

## 2026-12-07: full store built (stores/tmp/track-d)

`FT_STORE=stores/tmp/track-d uv run ft build` from scratch, exit 0, wall 10:55 (peak RSS 1.3 GB).
Retries 0 in every step.

| Step | Wall | Notes |
| --- | --- | --- |
| base | 53.0 s | embeddings 22.0 s (fastembed model fetched from HF Hub: cache was empty in this worktree), BOUGHT 22.8 s, SOLD 6.8 s; parquet count check all ok |
| cycles | 125.9 s | first cycle 78.2 s (feature build), others 3-7 s; additivity max err 2.31e-14; DRIVEN_BY != 6: 0; IN_CYCLE != 1: 0 |
| simulation | 6.2 s | 49 changes (24 data_revision, 24 price_change, 1 model_bump), 4 planners x 48 overrides; SimCheck clean |
| analogs | 462.7 s | tune 152.7 s on 459 validation launches, forecast 308.5 s; 3,928 cold-start forecasts, 19,640 BASED_ON, in_cycle 0, bad_identity 0 |

Nodes: Change 49, Customer 5,852, Cycle 12, Driver 13, Forecast 18,328, Override 192, Planner 4,
Product 4,707, Source 5, Theme 42, Week 106. Relationships: ADJUSTS 192, AFFECTS 348, BASED_ON
19,640, BOUGHT 480,971, COMPUTED_FROM 13, DRIVEN_BY 86,400, FOR 18,328, HAS_THEME 6,338, IN_CYCLE
14,400, IN_SOURCE 49, MADE 192, REVISES 9,900, SOLD 196,144, TARGETS 18,328. Directory store 44 MB.

## 2026-12-07: export (`ft export`, ADR-0019)

`ft export --out stores/tmp/track-d-export.rl`: relate clone, 6.5 s, counts match.
**Size 46,186,496 bytes = 46.2 MB (44.0 MiB)**: under the 50 MB limit and the 47 MB PCA trigger
(either unit), so no PCA. Without `Product.desc_emb` (measured on a throwaway clone): 15.0 MB, so
the embeddings are ~31 MB of it. Headroom to the trigger is only ~0.8 MB (decimal): re-measure
after WP5 merges.

## 2026-12-07: viewer JSON (`ft export-json`) and viewer/

paths.json 35.4 KB (3 SKUs: 22139, 21916, 21902), fva.json 1.3 KB, cold_start.json 12.7 KB
(23167). JSON from the directory store and from the .rl are byte-identical. Finding: on the real
store no override sits on the same forecast as a logged change in its window (27 override/change
pairs, none in the window), so a demo path takes the override from any cycle of the same SKU and
target week (export/demo_candidates).

## 2026-12-07: tests and check

`tests/test_export.py` (18 tests): export on the fixture graph (clone path, rebuild fallback,
fallback after a failing clone, count mismatch keeps DEST, bad destinations), viewer JSON shape +
byte determinism on the fixture graph and the built store, FVA rows equal `fva/by_planner`,
goldens for `queries/export/*` (`queries/golden/export_*.json`, regenerate with
`python -m tests.goldens_track_d`), viewer page pins Cytoscape and loads the three files, and
4 `store`-marked tests on the exported `.rl` (size < 50 MB, counts = directory store, desc_emb
present, same viewer JSON). `store` tests read `FT_EXPORT_RL` (else the committed store).
`FT_STORE=stores/tmp/track-d FT_EXPORT_RL=stores/tmp/track-d-export.rl make check`: ruff, pyright
clean; **434 passed, 2 deselected (`cli`), 0 skipped**. Query times on the full store: demo_candidates
176 ms, cold_start_candidates 12 ms (rewritten from 1.8 s: LIMIT before the BASED_ON match), path
queries <= 21 ms. `make viewer` serves index, app.js and the three JSON files (HTTP 200); not
checked in a real browser. Cytoscape SRI hash: TODO (needs the file; no download).

## 2026-12-07: lean export step 1: property audit (`ft audit-properties`)

`src/forecasttrail/graph/property_audit.py` + `ft audit-properties [--refs]` list every
(label/type, property) in the store with its references: Cypher reads resolved to the label/type
bound to the variable (queries/**/*.cypher plus Cypher strings in tests/**/*.py and agent code;
UNWIND/WITH aliases skipped; unlabeled variables count for every owner with that key), quoted
keys in agent tools / viewer code, and docs/plan.md §3 lines naming owner and key. On
stores/tmp/track-d: 51 properties; 45 read; 6 unreferenced (written by one load query only):
BOUGHT.qty, BOUGHT.n_orders, SOLD.revenue, SOLD.price, Customer.country, Theme.keywords (theme
matching reads config/themes.toml). These six are `[export] drop_properties` in settings.toml;
the command exits 1 if a drop-list entry is referenced. Notable keeps: Product.price_band
(tests/test_load.py checks it on the built store), Product.is_launch (agent/product), BOUGHT.first_week
(week1, leakage L-a), DRIVEN_BY.feature_value (viewer).

## 2026-12-07: Cytoscape vendored (owner-approved single download)

viewer/vendor/cytoscape.min.js (3.30.2 from jsDelivr, 373,304 bytes, sha256 83e8c54a...ac81) and
viewer/vendor/cytoscape.LICENSE (MIT, same package). index.html loads `vendor/cytoscape.min.js`;
no CDN, SRI TODO removed. README third-party list updated. The file is not executed locally.

## 2026-12-07: clean-build rule (owner) in `ft export`

`graph/build_record.py`: a full `ft build` (every declared step, base included) writes
`<store>.build.json` after its connection closes (steps + SHA-256 of manifest, node/relationship
snapshots and WAL); any `ft build` run first clears it. `ft export` refuses a source without a
record, with a partial-steps record, or whose fingerprint changed (any later write: `ft build
--step`, record_override, the two-writer workload, `relate serve`). Read-only opens keep it valid
(tested). Tests: no record, partial record, record_override and writers_progress writes each
refused, read-only open keeps it. `stores/*.build.json` git-ignored; Makefile help says it.
Lean export implemented: clone to a scratch directory, drop the settings' properties there
(`export/drop_node_property`, `export/drop_rel_property`, dynamic `$(...)` label/type), clone
again to the .rl (compacted); verified: counts equal, properties = source minus drop list.
Rebuild started (`ft build --force`) so stores/tmp/track-d carries a record.

## 2026-12-07: lean export measured (clean rebuild with record)

Clean rebuild `ft build --force` into stores/tmp/track-d: 632.9 s wall, record written.
`ft export --out stores/tmp/track-d-export.rl`: 31 s (clone, drop 6 properties, clone again),
counts and properties verified. **Size 46,186,496 → 43,814,912 bytes (46.2 → 43.8 MB decimal;
44.0 → 41.8 MiB)**: the six dropped properties were only 2.4 MB (integers/floats compress well
in parquet; desc_emb is ~31 MB of the file). Under the 47 MB PCA trigger with ~3.2 MB headroom.
Size limits now use decimal MB (stricter); the CLI prints bytes too.

## 2026-12-07: tests against the lean export (no golden or expectation edited)

Lean .rl cloned to a directory (`relate clone stores/tmp/track-d-export.rl stores/tmp/track-d-lean`)
so the built-store fixture can open it. `FT_STORE=stores/tmp/track-d-lean
FT_EXPORT_RL=stores/tmp/track-d-export.rl pytest -m "not llm and not cli"`: **447 passed, 2
deselected, 0 skipped**, including every built-store golden (base counts, analog, sim, export),
test_agent_tools, test_mcp_server, test_replay, test_cypher_guard (these four use fixture graphs)
and the 4 `store` tests on the lean .rl. Extra check on real data: every read query in queries/
(35, excluding load/fixture/schema/writes) run with real params on the full working store and on
the lean .rl: 33 identical results; only meta/node_property_types and meta/rel_property_types
differ (by the six dropped properties, as intended).

## 2026-12-07: demo story (owner) and override labels

Viewer JSON: every Override is drawn on its own forecast (ADJUSTS to that cycle's Forecast node;
`other_cycle: true` and a dotted "ADJUSTS (other cycle)" edge when it is not the displayed
forecast), its label is "override from cycle <id>: <delta>", and `paths[].overrides` carries
cycle, forecast, on_displayed_forecast, model/final/actual and FVA (|model - actual| - |final -
actual|, missing SOLD = 0). The summary panel says "forecast of cycle X (not the displayed
forecast)". `paths.json.default_sku` = the first path with both story flags; the viewer selects it.

**Video pick (real store stores/tmp/track-d, current explain/change):** SKU **22139** RETROSPOT TEA
SET CERAMIC 11 PC, target week **2011-W40**.
- (a) Cycles **2011-W36 → 2011-W37** (REVISES delta +77.4 units): explain/change's top driver
  rolling_4 (x1.139) names source sales_history and the SIMULATED data revision "late-booked
  wholesale order revises 22139 sales in 2011-W34..2011-W36 (last 3 known weeks) by +52%".
- (b) Cycle **2011-W38**: SIMULATED christmas_booster override +20% on forecast
  22139:2011-W38:2011-W40 (model 102.33 → final 122.80, actual 105): FVA −15.13 units (hurt).
Only other qualifying path: 21916 (W36→W37 revision, W38 christmas_booster override, FVA +15.40).
Recheck after the WP5 merge: explain/change gains a base_value row and drops horizon, which can
change the top-3 rows and so flag (a). JSON now 51.1 KB; .rl and directory store give identical JSON.

## 2026-12-07: round 2 closed

ADR-0019 updated (lean export with audit table, size before/after, clean-build rule, PCA only if
still > 47 MB after WP5 and WP7b, vendored Cytoscape, override labels). Plan §3 row for the drop
queries. `FT_STORE=stores/tmp/track-d FT_EXPORT_RL=stores/tmp/track-d-export.rl make check`: ruff
and pyright clean, **448 passed, 2 deselected (`cli`), 0 skipped**. Not committed.
