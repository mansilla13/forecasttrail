# ForecastTrail demo video: script (2:00 max)

Recorded and edited by the owner (rules §4). Every number spoken or shown comes from
`eval/report.md` or `viewer/data/*.json` (checked by `tests/test_submission_numbers.py`); numbers
in the live MCP beat are whatever the tool returns on screen, never read from this script.
Simulated data is labeled as simulated on screen in every beat where it appears.

Setup before recording: `make viewer` running (http://localhost:8000, Explained change, SKU
22139, default view); a terminal in the repo with Claude Code and the MCP server added
(`claude mcp add forecasttrail -- uv run forecasttrail-mcp`); a second terminal at an empty
folder for the last beat.

| Time | On screen | Narration |
| --- | --- | --- |
| 0:00-0:12 | Title card "ForecastTrail", then the viewer header line "Every forecast explains itself". | "Every week, demand planners re-forecast thousands of products, and then spend the week explaining why the numbers moved. ForecastTrail stores the whole planning process as one graph in Relate, so every forecast can explain itself." |
| 0:12-0:40 | Viewer, SKU 22139, target week 2011-W40, default view (shot a): the orange path Change → sales_history → sku_age / rolling_4 → the two forecasts. Click the data_revision node; the side panel shows "Why it changed" and the logged change once, "reached via" its drivers, with "×1.37". | "Here is one product's week-40 forecast, made in two consecutive planning cycles. It went up. The graph walks from the forecast to its SHAP drivers, to the data source they read, to a logged change: a simulated late wholesale order. The change is named once, with the drivers that carry it, and its measured counterfactual effect: this change moved the forecast by ×1.37." |
| 0:40-1:00 | Click the dimmed override branch (shot b): "override from cycle 2011-W38: +20% SIMULATED", "−15.1 units: override hurt". Then the "FVA by planner" tab. | "Planners override forecasts. Every override is scored by forecast value added. This simulated Christmas booster added 20 percent and cost 15.1 units of accuracy on this forecast. Across all its overrides, its FVA is −5.09 units: on this data, none of the simulated planners that only use known information helped." |
| 1:00-1:30 | Claude Code terminal. Type: "Why did the forecast for SKU 21913, target week 2011-W35, change between cycles 2011-W33 and 2011-W34?" Show the tool call (`explain_change`) and the answer with the simulated price change and its ratio. | "Here is another example, through MCP, so any MCP client can ask. Claude Code asks about a different product; the explain tool runs a named, read-only Cypher query and returns the drivers, the simulated price cut behind them and its measured effect. The numbers on screen come from the graph, not from the model." |
| 1:30-1:50 | On-screen table (built from `eval/report.md`, one row at a time): explainer names the planted change, material cases: 0.965 / blamed on planted no-op changes: 0.890 (lineage version: 0.000) / lineage version, material cases: 0.781, pre-registered limit failed / model WAPE 0.650 vs Croston 0.618 / graph feature dWAPE -0.0026 [-0.0145, 0.0069]. | "We tested the explanations with planted fake changes. A stricter lineage version stopped the false blame, but it also missed real causes, so it failed its pre-registered test and is not the default. And the graph features did not improve accuracy; we report that too." |
| 1:50-2:00 | Empty terminal: `git clone …`, `cd forecasttrail`, `make setup`, `make demo` (speed-ramped), ending on the demo's first table. | "Clone it, run make setup and make demo: no API key, no LLM, and the committed graph answers in minutes." |

Recording notes:

- The rigor beat's on-screen table is the only place its numbers appear; the narration gives the
  takeaway only.
- Keep the cursor still while the narration names a number; the number must be visible on screen
  when it is spoken.
- Speed-ramp `make setup` in the last beat; do not cut the moment the demo output appears.
- If the live MCP answer differs from a previous take, keep the take whose numbers match the
  tool output on screen; do not re-record narration with numbers from this script.
