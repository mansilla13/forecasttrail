# ForecastTrail demo video: script (2:00 max)

Recorded and edited by the owner (rules §4). Eight beats, about 250 words of narration.

Every number spoken or shown comes from `eval/report.md` or `viewer/data/*.json`, checked by
`tests/test_submission_numbers.py`. Spoken roundings are allowed only through that test's
explicit mapping table (see "Number sources" below). Numbers in the live MCP beat are whatever
the tool returns on screen, never read from this script. Simulated data is labeled as simulated
on screen in every beat where it appears.

Setup before recording: `make viewer` running (http://localhost:8000, Explained change, SKU
22139, default view); a terminal in the repo with Claude Code and the MCP server added
(`claude mcp add forecasttrail -- uv run forecasttrail-mcp`); a second terminal at an empty
folder for the last beat.

| Time | On screen | Narration |
| --- | --- | --- |
| 0:00-0:10 | Hook. Large text: "SKU 22139, week-40 forecast: 82.7 (cycle 2011-W36) → 160.2 (cycle 2011-W37)". | "Monday morning. Sales asks: why did this forecast almost double since last week? Usually, nobody can answer. ForecastTrail can." |
| 0:10-0:20 | Terminal: `ls -lh stores/forecasttrail.rl`. Then the schema image. **Schema image: to produce (owner)**; `docs/design.md` has the node and relationship tables ("Graph schema") and an architecture diagram, but no schema diagram. | "It stores the whole planning process (forecasts, drivers, data changes, overrides) as one connected graph in Relate: a single file, embedded in the app, no server." |
| 0:20-0:45 | Viewer, shot (a): SKU 22139, target week 2011-W40, cycles 2011-W36 → 2011-W37, the orange path Change → sales_history → sku_age / rolling_4 → the two forecasts. Click the data_revision node: the side panel shows the SIMULATED change once, "reached via" its drivers, with its measured effect "×1.37". | "Follow the path: the forecast, the drivers whose contributions changed, the data they read, and a logged change, here a simulated late wholesale order. Its measured effect: this forecast is 37 percent higher than without it. Every explanation shows its evidence." |
| 0:45-1:00 | Shot (b): click the dimmed override branch, "override from cycle 2011-W38: +20% SIMULATED", "FVA −15.1 units: override hurt". Then the "FVA by planner" tab. | "Overrides are scored too. This simulated Christmas boost cost 15 units of accuracy on its forecast, and across all its overrides it did not help. Managers see which adjustments to keep." |
| 1:00-1:10 | Viewer, "Cold start" tab: a new product's forecast band and its analog products. | "New products get forecasts from similar past launches, found by vector search inside the same graph, using only launches known at that time." |
| 1:10-1:35 | Claude Code terminal. Type: "Why did the forecast for SKU 21913, target week 2011-W35, change between cycles 2011-W33 and 2011-W34?" Show the tool call (`explain_change`) and the answer with the SIMULATED price change and its measured effect. | "Any MCP client can ask its own questions. Here, Claude Code asks about another product. The tool runs a read-only Cypher query, so the answer comes from the graph: a simulated price cut and its measured effect." |
| 1:35-1:52 | On-screen table, one row at a time: "false blame on fakes outside the model's read weeks: 0.89 → 0 (lineage version)" / "injected (simulated) causes found: 0.965 → 0.781, failed pre-registered test, not the default" / "graph features: no accuracy gain". | "How far can you trust an explanation? We planted fake changes to find out. A stricter version stopped the false blame on fakes that touched nothing the model reads, but missed some injected causes, so it failed our pre-registered test. That's why every cause shows its measured effect: you can check it." |
| 1:52-2:00 | Empty terminal: `git clone …`, `cd forecasttrail`, `make setup`, `make demo` (speed-ramped), ending on the demo's first table. | "Clone it and run two commands: first answer in under a minute, no API key. Auditable forecasting: connected context, made explainable." |

## Number sources

| Spoken or shown | Source |
| --- | --- |
| "82.7", "160.2" | SKU 22139 week-40 forecast values of cycles 2011-W36 and 2011-W37 in `viewer/data/paths.json`, to 1 decimal |
| "×1.37" | the 22139 MOVED ratio in `viewer/data/paths.json`, to 2 decimals |
| "37 percent" | round((ratio − 1) × 100) of that same MOVED ratio |
| "−15.1 units" | the 22139 Christmas override's FVA in `viewer/data/paths.json`, to 1 decimal |
| "15 units" | round(\|FVA\|) of that same override |
| "did not help" | christmas_booster FVA in `eval/report.md`: its CI includes 0, so "did not help", not "made forecasts worse" |
| "0.89" | decoy_data_revision false attribution top-1 0.890 in `eval/report.md` |
| "0.965 → 0.781" | data_revision material top-1, old vs week-level lineage, in `eval/report.md` |

The rigor beat says the stricter version stopped false blame only on fakes "that touched nothing
the model reads": decoys that claim a week a moving driver reads were still named top-1 in a
share of 0.583 of pairs (`eval/report.md`, read-week decoys).

## Production checklist

- Burned-in subtitles.
- Terminal font 18-20 pt.
- Browser zoom 125-150%.
- Export at 1080p.
- Voice recorded separately from the screen capture.
- Record the MCP beat 3-4 times and keep the clearest take; if its numbers differ between takes,
  keep a take whose narration matches the tool output on screen.
- Keep the cursor still while the narration names a number; the number must be visible on screen
  when it is spoken.
- Speed-ramp `make setup` in the last beat; do not cut the moment the demo output appears.
