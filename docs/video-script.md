# ForecastTrail demo video: script (2:00 max)

Recorded and edited by the owner (rules §4). Eight beats.

Every number spoken or shown comes from `eval/report.md` or `viewer/data/*.json`, checked by
`tests/test_submission_numbers.py`. Spoken roundings are allowed only through that test's
explicit mapping table (see "Number sources" below). Numbers in the live MCP beat are whatever
the tool returns on screen, never read from this script. Simulated data is labeled as simulated
on screen in every beat where it appears.

Setup before recording: `make viewer` running (http://localhost:8000, Explained change, SKU
22139, default view); a terminal in the repo with Claude Code and the MCP server added
(`claude mcp add forecasttrail -- uv run forecasttrail-mcp`); a second terminal at an empty
folder for the last beat. Title card: `docs/img/title-card.png` (**owner to add**).

| Time | On screen | Narration |
| --- | --- | --- |
| 0:00-0:11 | Title card (docs/img/title-card.png, **owner to add**): "RETROSPOT TEA SET · SKU 22139 · Forecast for week 40 · 82.7 (last week's run) → 160.2 (this week's run) · Why did it nearly double?" Footnote: data source, cycles 2011-W36 → 2011-W37, "the change behind this jump is simulated for the demo". Cut to the viewer on "Here, it's a trail." | "Monday, 9 a.m. This forecast nearly doubled in a week. Sales wants to know why. Usually, the answer is a shrug. Here, it's a trail." |
| 0:11-0:22 | Terminal: `ls -lh stores/forecasttrail.rl` → [`docs/img/browser_schema.png`](img/browser_schema.png) → [`docs/img/browser_22139.png`](img/browser_22139.png) (Neo4j Browser on `relate serve --read-only`). | "ForecastTrail records every step: forecasts, the signals behind them, data changes and manual edits, all connected in one Relate graph. One file, open even in Neo4j Browser." |
| 0:22-0:45 | Viewer, shot (a): SKU 22139, target week 2011-W40, cycles 2011-W36 → 2011-W37. Click along the path in step with each sentence: forecast → drivers → sales_history → the SIMULATED data_revision change. End on the dashed "measured effect ×1.37" edge. | "The forecast leads to the signals that shifted. The signals lead to the data they read. And the data leads to the culprit: a late wholesale order, simulated for this demo. Replay the forecast without it, and you see its weight: times 1.37, on its own. Evidence, not a guess." |
| 0:45-1:02 | Shot (b): click the dimmed override branch, "override from cycle 2011-W38: +20% SIMULATED", "FVA −15.1 units: override hurt". Then the "FVA by planner" tab. | "Forecasts aren't only changed by data. People change them too, and that's recorded. This simulated Christmas boost made the forecast 15 units worse, and over 48 tries it didn't help. Now managers know which edits to keep." |
| 1:02-1:14 | Viewer, "Cold start" tab: the new product → the past products it is based on (BASED_ON analogs) → its forecast range table. | "A brand-new product with no history? Its description becomes a vector, and Relate's vector index finds similar past launches, using only what was known on launch day." |
| 1:14-1:35 | Claude Code terminal. Type: "Why did the forecast for SKU 21913, target week 2011-W35, change between cycles 2011-W33 and 2011-W34?" Highlight the `explain_change` tool call (on-screen label: "MCP · read-only Cypher") and the answer with the SIMULATED price change and its measured effect. | "Any MCP client can query it. Here, Claude Code calls our explain-change tool: parameterized, read-only Cypher queries on Relate. The answer is grounded in the graph: a simulated price cut and its measured effect. The same tools also run with a free local model." |
| 1:35-1:52 | Large text: "Hidden late-data changes that moved a forecast: found in 96.5% of cases" / "Price changes: 42% · full results in the report", footnote "changes simulated for the test". Then terminal: `make build && uv run ft eval e3a` (caption: "about 12 minutes on a 32-core machine; no raw-data download"). | "And don't take our word for it. We hid late-data changes; when one moved a forecast, ForecastTrail found it in 96.5 percent of cases. Where it struggles is in the report, and anyone can rerun the test." |
| 1:52-2:00 | Empty terminal: `git clone …`, `cd forecasttrail`, `make setup`, `make demo` (speed-ramped), ending on the demo's first table, then the logo ([`docs/img/brand/logo-dark.svg`](img/brand/logo-dark.svg)). | "Clone it. Two commands. An answer in under a minute, no API key. ForecastTrail: auditable forecasting." |

Notes on wording: the narration says "signals" for drivers and "manual edits" for overrides, for
viewers new to the project; the viewer and docs keep "drivers" and "overrides". The rigor beat
(failed pre-registered test, decoy false blame, graph-feature null result) is no longer in the
video; it stays in the README Results and the technical report, unchanged.

## Number sources

| Spoken or shown | Source |
| --- | --- |
| "82.7", "160.2" | SKU 22139 week-40 forecast values of cycles 2011-W36 and 2011-W37 in `viewer/data/paths.json`, to 1 decimal |
| "×1.37", "times 1.37" | the 22139 MOVED ratio in `viewer/data/paths.json`, to 2 decimals |
| "−15.1" | the 22139 Christmas override's FVA in `viewer/data/paths.json`, to 1 decimal |
| "15 units" | round(\|FVA\|) of that same override |
| "48 tries" | christmas_booster n in the FVA table of `eval/report.md` |
| "didn't help" | christmas_booster FVA in `eval/report.md`: its CI includes 0, so "didn't help", not "made forecasts worse" |
| "96.5%", "96.5 percent" | E3a data_revision, \|effect\| > 0.05, top-1 0.965 in `eval/report.md`, × 100 |
| "42%" | E3a price_change, \|effect\| > 0.05, top-1 0.422 in `eval/report.md`, × 100, rounded |
| "about 12 minutes" | clean clone: `make build` 615 s + `uv run ft eval e3a` 125 s = 740 s, 32 cores (`docs/progress.md`); E3a results byte-identical to the committed ones except the run-time fields |
| "under a minute" | the clean-clone run: `make setup` + `make demo` to the first demo table in 46 s (`docs/progress.md`, README badge) |

## Production checklist

- Burned-in subtitles.
- Terminal font 18-20 pt.
- Browser zoom 125-150%.
- Export at 1080p.
- Voice recorded separately from the screen capture.
- "Simulated" visible on screen whenever a simulated change or override is shown (title card
  footnote, viewer labels, MCP answer, the footnote on the rigor card).
- Record the MCP beat 3-4 times and keep the clearest take; if its numbers differ between takes,
  keep a take whose narration matches the tool output on screen.
- Keep the cursor still while the narration names a number; the number must be visible on screen
  when it is spoken.
- Speed-ramp `make setup` in the last beat; do not cut the moment the demo output appears.
- Last frame: the dark logo on a dark background.
