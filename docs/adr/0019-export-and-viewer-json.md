# ADR-0019: `.rl` export path and the JSON viewer

- Status: proposed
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
  `agent/cold_start` by name). Demo paths are picked by `export/demo_candidates` (an override on
  the newer forecast and a non-model-bump Change whose Source feeds one of its drivers; largest
  `|REVISES.delta|` first), one per SKU, `[viewer] demo_paths` of them; `--sku` overrides.
  Nodes the graph marks as simulated carry `simulated: true` and the viewer draws them dashed.
- Cytoscape.js 3.30.2 from jsDelivr, pinned; the SRI hash is a TODO (computing it needs the file,
  and the build session had no network).

## Consequences
- The rebuild fallback reproduces only what the build steps write: writes made after the build
  (e.g. an agent's `record_override`) make the count check fail instead of silently dropping them.
- The viewer needs `make export-json` after every rebuild; `viewer/data/*.json` are committed with
  the `.rl` (they must come from the same store: a `store` test compares the JSON from both).
- The JSON uses the `explain/change` and `fva/by_planner` rows as WP5 leaves them (pass-through);
  a column change there changes the viewer tables but not the export code.
