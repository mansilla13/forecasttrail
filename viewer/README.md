# viewer/

The browser viewer: click through why a forecast changed, whether each planner's manual edits
helped (FVA), and forecasts for new products, without installing anything. It reads JSON exported
from the graph into `viewer/data/`. Run `make viewer` and open http://localhost:8000.

Static, zero-install browser viewer (WP8, ADR-0019). relate-wasm 1.5.0 cannot open a `.rl` file,
so the viewer uses the design doc's fallback: JSON subgraphs exported from the store and drawn with
Cytoscape.js 3.30.2, vendored in `vendor/` (MIT, `vendor/cytoscape.LICENSE`): no network, no build step.

```bash
make export-json   # ft export-json: store -> viewer/data/{paths,fva,cold_start}.json
make viewer        # serve this folder on http://localhost:8000
```

- `paths.json`: explained forecast changes for every SKU that has one (`export/demo_candidates`,
  one path per SKU; 6 today), default 22139 (the video story); the forecast's revision chain
  (`REVISES`), its SHAP drivers (`DRIVEN_BY`) and their sources (`COMPUTED_FROM`), logged changes
  (`AFFECTS`, `IN_SOURCE`) and planner overrides (`ADJUSTS`, `MADE`), plus the `explain/change` rows.
- `fva.json`: the `fva/by_planner` rows as the query returns them.
- `cold_start.json`: cold-start launches (curve, `BASED_ON` analogs, actual sales), about
  `[viewer] cold_start_target` (100) of them by a fixed rule, never by accuracy: order the test
  launches by (launch_week, sku) and take every k-th, k = ceil(n / target), plus
  `[demo] cold_start_sku` (the video launch, listed first: the default example). All JSON together:
  1.29 MB (cap `max_json_mb` 2.0, unchanged).

Simulated nodes (changes, planners, overrides) carry `simulated: true` and are drawn with a dashed
border. Opening `index.html` from disk does not work (browsers block `fetch` of `file://`); serve it.

`make viewer-gif` (WP8 part 2) drives this page in headless Chromium (`make browser` once) and
writes the README screenshots and GIF of `[viewer.shots]` in config/settings.toml to docs/img/.
Each frame gets a one-line caption bar above the page (templates in `[viewer.shots.captions]`,
numbers filled from the JSON: MOVED ratio, -round(FVA)); the viewport grows so the side panel fits.

Explained change view (`explainSubgraph` / `pathElements` in app.js, from the JSON only):
- Default: the explanation subgraph: the two compared forecasts (`explained`), the explanation's
  drivers and their sources, the logged change(s), and each override with its planner and adjusted
  forecast as a dimmed side branch. "Show all drivers and cycles" draws the full path graph.
- Layered left to right (preset positions): Change -> Source -> Driver -> Forecast (-> Product in
  the full view); each column is stacked so no two node + label boxes overlap.
- The explanation path (Change -IN_SOURCE-> Source <- Driver <- compared forecast, MOVED, REVISES
  between the compared pair) is thick orange; everything else is dimmed. Edge labels show on
  hover or selection only.
- Side panel: "Why it changed" factors as ×1.33, OTHER as "other drivers (combined)", and last a
  "remaining stored drivers: <names> (combined)" row so the factors multiply to the forecast
  ratio (ADR-0016 note), FVA to one
  decimal with a verdict by sign (positive: override helped, negative: hurt, 0: no effect;
  `FVA_VERDICT`), forecasts in words ("forecast made in W37 for W40"); helpers `fmtFactor`,
  `fmtFva`, `plainForecast`, `plainDriver`.
- Logged-changes table (grouped by change, readers first, as exported): plain kind and week, each
  "reached via" driver with its factor (×1.14) and whether it reads the changed weeks.
- Overrides table: override, planner by readable name ("Christmas booster (simulated)", from the
  planner id and the simulated flag), short "applies to" ("W38 forecast (other cycle)"), and the
  FVA with its verdict on its own line.
- Forecast node labels never wrap; the graph is fitted and aligned to the top of its pane.
- One rounding rule for every number on screen: half away from zero (`roundHalfAway`,
  `fmtFixed`), the same steps as `round_half_away` in forecasttrail/viewer_shots.py, which the
  page check and the captions use.
- Selected element panel: a plain sentence by default (e.g. a change: "Effect: ×1.37 on the W37
  forecast (simulated data revision, +52%)", ratio/effect_cycle/kind/magnitude from the JSON;
  forecasts, drivers, overrides, planners, sources and edges have their own), and the raw fields
  in a collapsed "Raw fields" section. There `effect` carries its definition, "effect = (value −
  value without the change) ÷ value", so 0.27 is not read as +27% (`plainSummary`, `rawTable`).
- Final round: "Why it changed" sorted by |log factor| (base_value last); "reached via" one
  driver per line, "✓ reads changed weeks" / "✗ doesn't" (full wording in the tooltip); the
  measured effect (MOVED) is a thin dashed edge labelled "measured effect ×1.37", routed below
  every node and up the gutter right of its target's column, entering it level (`routeMoved`); planner nodes show their readable name; columns stretch vertically
  to fill the pane (`fillPane`). Graph labels 16 px, side panel 14 px.
- Shots are captured 1040 px wide; `make viewer-gif` measures the rendered font of the narrated
  numbers (×1.37, |FVA|, the compared forecasts' labels, the measured-effect label) scaled to
  `readme_width` (880) and refuses below `min_readable_px` (11), and refuses if the MOVED curve
  crosses an explanation-path or ADJUSTS edge or enters any other node + label box (both views).
- Browser test `test_viewer_node_labels_do_not_overlap` checks the label boxes pairwise in both
  views; `make viewer-gif` refuses to write on an overlap.
