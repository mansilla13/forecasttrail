# ADR-0019: `.rl` export path and the JSON viewer

- Status: accepted
- Date: 2026-12-07

## Context
WP8 ships `stores/forecasttrail.rl` (< 50 MB, counts match the directory store) and a browser
viewer. The design doc prefers a WASM viewer opening the committed `.rl`, with "JSON export +
Cytoscape" as fallback. Track C found that relate-wasm 1.5.0 has no API to open a `.rl` file (only
`opfs://` stores inside a browser worker), so the WASM path would need us to rebuild the graph in
the browser. The design doc also names a "Python exporter" fallback for when `relate clone` is
unavailable, without saying what it does.

## Options
1. Export: `relate clone` only. 2. `relate clone`, else a generic Python copier (dynamic labels
   `$(...)` work in relate-db 1.5.0, but copying 700k relationships needs a cross-label id index and
   vector round-tripping). 3. `relate clone`, else rebuild the graph straight into the `.rl` with the
   registered build steps.
4. Viewer: WASM (blocked: no `.rl` open). 5. JSON subgraphs + Cytoscape.js from a CDN.

## Decision
- `ft export` (`make export`): `relate clone SRC DST.rl` into `DST.partial.rl`; if the CLI is
  missing or fails, rebuild into it with every implemented build step (option 3). The partial
  file is opened read-only and its node/relationship counts must equal the source's before it
  replaces DST; otherwise DST is untouched. DST may only be the committed store or a store under
  `stores/tmp`. Size over `[export] max_mb` fails; over `pca_trigger_mb` exits 2 (owner rule:
  stop and ask before PCA).
- Viewer (option 5): `ft export-json` writes three canonical JSON files to `viewer/data/`
  (`paths.json`, `fva.json`, `cold_start.json`; sorted keys, floats rounded to
  `[viewer] float_digits`, no embeddings). All values come from named queries
  (`queries/export/*`, plus `explain/change`, `fva/by_planner`, `sim/planners`, `agent/product`,
  `agent/cold_start` by name). Demo paths are picked by `export/demo_candidates` (a non-model-bump
  Change in (c1, c2] whose Source feeds one of the newer forecast's drivers, and an override on
  some forecast of the same SKU and target week; largest `|REVISES.delta|` first), one per SKU,
  every SKU with a candidate (`export/demo_candidates`, capped by `[viewer] candidate_limit`;
  hitting the cap fails); `--sku` overrides. Cold-start examples: every k-th test launch by
  (launch_week, sku), k = ceil(n / `[viewer] cold_start_target`), plus `[demo] cold_start_sku`
  (listed first, the viewer's default), never by accuracy. Order: the video story first (explain/change
  names a logged data revision, and a later cycle has an override; `paths.json.default_sku`), then
  paths whose explain/change rows name a source. Nodes the graph marks as simulated carry
  `simulated: true` and the viewer draws them dashed.
- Overrides (owner, 2026-12-07): on the real store no override sits on a forecast whose window has
  a logged change, so a path shows overrides from other cycles of the same SKU/week. Each is drawn
  on its own forecast (ADJUSTS to that cycle's Forecast node, dotted edge when it is not the
  displayed forecast), labeled "override from cycle <id>", and carries its FVA. The simulation is
  unchanged.
- Cytoscape.js 3.30.2 vendored in `viewer/vendor/` with its MIT license (owner-approved single
  download); the page loads no URL and works offline (tested).
- **Lean export (owner, 2026-12-07).** The committed `.rl` keeps only properties that something
  reads; the working store keeps everything. `ft audit-properties` lists every stored property
  with its references (Cypher reads resolved to the variable's label/type in queries/ and in the
  Cypher strings of tests and agent code; quoted keys in agent/viewer code; docs/plan.md §3).
  `[export] drop_properties` in settings.toml lists what the export removes; `ft export` refuses an
  entry that is referenced. Dropped (all "written by one load query only, read by nothing"):

  | Property | Rows | Audit evidence |
  | --- | --- | --- |
  | `BOUGHT.qty` | 480,971 | only `load/bought`; plan: week-1 analogs never use whole-period totals |
  | `BOUGHT.n_orders` | 480,971 | only `load/bought` |
  | `SOLD.revenue` | 196,144 | only `load/sold` |
  | `SOLD.price` | 196,144 | only `load/sold`; model features read prices from parquet |
  | `Customer.country` | 5,852 | only `load/customers` |
  | `Theme.keywords` | 42 | only `load/themes`; theme matching reads config/themes.toml |

  Kept despite few readers: `Product.price_band` (tests/test_load.py checks it on the built store),
  `Product.desc_emb` (analog search; owner rule: self-contained `.rl`), `Product.curve_complete`,
  `first_sale`, `BOUGHT.first_week` (leakage rules). Mechanism: clone to a scratch directory, drop
  there (`export/drop_*_property`), clone again to the `.rl` (compacted snapshot); verified: counts
  equal, properties = source minus the drop list. **Size: 46,186,496 → 43,814,912 bytes (46.2 →
  43.8 MB)**; the embeddings are ~31 MB of it. All goldens and agent-tool tests pass unchanged on
  the lean export, and every read query returns identical rows on both.
- **Clean-build rule (owner, 2026-12-07).** The committed `.rl` is always produced from a clean
  build: `ft build` from scratch (every declared step, base included) into a fresh store, never a
  store that the two-writer demo, an agent (`record_override`) or `relate serve` has written to.
  A full build writes `<store>.build.json` (steps + SHA-256 of the store's manifest, snapshots and
  WAL); any build run clears it first; `ft export` refuses a missing, partial or stale record.
- **PCA** (128-d `desc_emb`) stays the fallback only if the lean export is still above 47 MB after
  the WP5 and WP7b merges (then: owner sign-off on the < 2% E4 change, as in docs/plan.md WP8).

## Consequences
- The rebuild fallback reproduces only what the build steps write; with the clean-build rule the
  source never has later writes. Without the CLI the fallback drops properties in place, so the
  file does not shrink (no compaction).
- Exporting takes a full rebuild (~11 min) whenever the working store was used by a demo or agent.
- Size limits use decimal MB (stricter than MiB).
- The audit is heuristic (regex over Cypher, no parser): an unresolved access counts for every
  owner of the key, so it errs toward keeping. Agent free-form `run_cypher` questions about the
  dropped properties (e.g. country) get no data from the committed `.rl`.
- The viewer needs `make export-json` after every rebuild; `viewer/data/*.json` are committed with
  the `.rl` (they must come from the same store: a `store` test compares the JSON from both).
- The JSON uses the `explain/change` and `fva/by_planner` rows as WP5 leaves them (pass-through);
  a column change there changes the viewer tables but not the export code.
