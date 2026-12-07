# viewer/

Static, zero-install browser viewer (WP8, ADR-0019). relate-wasm 1.5.0 cannot open a `.rl` file,
so the viewer uses the design doc's fallback: JSON subgraphs exported from the store and drawn with
Cytoscape.js 3.30.2, vendored in `vendor/` (MIT, `vendor/cytoscape.LICENSE`): no network, no build step.

```bash
make export-json   # ft export-json: store -> viewer/data/{paths,fva,cold_start}.json
make viewer        # serve this folder on http://localhost:8000
```

- `paths.json`: explained forecast changes, one per SKU (selector): the forecast's revision chain
  (`REVISES`), its SHAP drivers (`DRIVEN_BY`) and their sources (`COMPUTED_FROM`), logged changes
  (`AFFECTS`, `IN_SOURCE`) and planner overrides (`ADJUSTS`, `MADE`), plus the `explain/change` rows.
- `fva.json`: the `fva/by_planner` rows as the query returns them.
- `cold_start.json`: a launch's cold-start curve, its `BASED_ON` analogs and actual sales.

Simulated nodes (changes, planners, overrides) carry `simulated: true` and are drawn with a dashed
border. Opening `index.html` from disk does not work (browsers block `fetch` of `file://`); serve it.

`make viewer-gif` (WP8 part 2) drives this page in headless Chromium (`make browser` once) and
writes the README screenshots and GIF of `[viewer.shots]` in config/settings.toml to docs/img/.
