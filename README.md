<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/brand/logo-dark.svg">
  <img alt="ForecastTrail: auditable forecasting" src="docs/img/brand/logo-light.svg" width="460">
</picture>

# ForecastTrail

**Auditable forecasting on Relate by Neo4j: a demand-planning graph where every forecast explains
itself: why it moved, which planner override helped, and which past products a new one is
forecast from.**

[![CI](https://github.com/mansilla13/forecasttrail/actions/workflows/ci.yml/badge.svg)](https://github.com/mansilla13/forecasttrail/actions/workflows/ci.yml)
![tests passing: 630+](https://img.shields.io/badge/tests%20passing-630%2B-brightgreen)
![ADRs: 18](https://img.shields.io/badge/ADRs-18-blue)
![46 s to first result](https://img.shields.io/badge/first%20result-46%20s-blue)
![no API key](https://img.shields.io/badge/API%20key-not%20needed-brightgreen)

**Technical report:** [PDF](docs/forecasttrail-technical-report.pdf) ·
[Markdown](docs/technical-report.md) (method, results, limitations)

**▶ [Watch the 2-minute demo](https://youtu.be/DMrKH8nCiLk)**

**Live viewer:** https://mansilla13.github.io/forecasttrail/ (static, built from the committed data)

<img src="docs/img/viewer_22139.gif" width="880" alt="SKU 22139: why the week-40 forecast changed between planning cycles">

```bash
make setup    # Python 3.12 + dependencies (uv), checks the environment
make demo     # three planner questions answered from the committed store: no LLM, no API key
make viewer   # the same graph in the browser: http://localhost:8000
```

First result in under a minute: 46 s from `git clone` to `make demo` output, measured on a
clean clone (empty uv cache) following only this README.

**30-second tour.** Twelve weekly planning cycles of an online wholesaler (Online Retail II) are
stored as one Relate graph in which forecasts link to their SHAP drivers, the data sources behind
them, logged changes and planner overrides. A Cypher-only explainer walks those paths and names
the simulated data revision behind a material forecast change as the top cause in 0.965 of cases,
with the change's counterfactual effect printed next to it. Overrides from four simulated
planners are scored by Forecast Value Added: the Christmas booster's FVA is -5.09 units per
override, so it did not help. For new products, analogs found by vector search plus a launch-price penalty
beat vector-only search on day 0, and week-1 analogs beat both baselines on 8-week total error.

All planning events (data revisions, price changes, model bumps, planner overrides) are
**simulated** by this project and labeled as such; sales, forecasts and drivers are real model
output on the public dataset.

## For judges

| Criterion | Where to look |
| --- | --- |
| Relate and connected context | "Why Relate" and "How it uses Relate" below; "Explore the full graph in Neo4j Browser"; one Cypher query per file in `queries/`; same agent with no data, flat tables, and the graph: [docs/agent-comparison.md](docs/agent-comparison.md) |
| Functionality | `make setup && make demo` (first answer in about 46 s, no API key); the live viewer; MCP tools for any agent (`docs/mcp/agents.md`); CI tests |
| Usefulness | "Use case" (forecast value added, a standard planning practice) and the 30-second tour: SKU 22139's forecast 82.7 → 160.2, traced to one change with a measured effect of ×1.37 |
| Docs and reproducibility | "Setup and run", "What's in this repository", the technical report, `eval/report.md`, the ADRs in `docs/adr/` |
| Creativity | Counterfactual `MOVED` edges on every explanation, planted decoy changes to test the explainer, pre-registered evaluations with negative results kept |

Highlights: simulated late-data changes that moved a forecast are named as the cause in 96.5% of cases; 80% intervals cover 80.4% of actual sales; day-0 analogs beat vector-only search. What didn't work is reported in Results.

## Why Relate

**Why a graph, not a table?** One question, *why did this forecast change?*, crosses forecasts, the drivers behind them, the data each driver reads, the logged changes to that data, the planners' edits, and the measured effect of each change. In Relate that is one path you can read and show: the same path the viewer draws, Neo4j Browser displays, and AI agents query through MCP. Cold-start analogs come from a vector search in the same store. A worked example compares the same agent with no data, with flat tables, and with the graph: [docs/agent-comparison.md](docs/agent-comparison.md).

- **One embedded `.rl` file:** the whole graph ships as a single committed file
  (`stores/forecasttrail.rl`) that opens read-only from the embedded Python library, no server.
- **One graph for forecasts and their causes:** SHAP drivers, logged changes with their measured
  counterfactual effect (`MOVED`), planner overrides scored by FVA, and cold-start analogs found
  by vector search (`SEARCH`).
- **Parameterized Cypher:** one query per file in `queries/`, never built from strings.
- **Read-only `relate serve`:** the same file opens in Neo4j Browser over Bolt
  ([below](#explore-the-full-graph-in-neo4j-browser)).
- **Read-only MCP tools:** `forecasttrail-mcp` serves the same typed tools as `make demo`, with a
  guarded read-only `run_cypher`, to any MCP client.

## Use case

Demand planners re-forecast every week and spend much of the cycle explaining why numbers moved.
Gartner predicts only 5% of organizations will make at least 10% of supply chain planning decisions autonomously by 2030, and 84% of CSCOs expect agents to affect less than 10% of COGS, so planners stay in the loop and need to understand their forecasts.
([Gartner press release](https://www.gartner.com/en/newsroom/press-releases/2026-09-24-gartner-predicts-only-5-percent-of-organizations-will-make-at-least-10-percent-of-supply-chain-planning-decisions-autonomously-by-2030),
[Gartner article](https://www.gartner.com/en/articles/supply-chain-planning-talent-readiness))
ForecastTrail answers three questions with paths in one graph:

1. **Why did this forecast change since last cycle?** Forecast → drivers (SHAP) → data source →
   logged change (a late wholesale order, a price change, a model change), each named change shown
   once with its measured counterfactual effect and the drivers that carry it.
2. **Which overrides actually helped?** Forecast value added (FVA) per planner and reason.
3. **What will this new product sell in its first 8 weeks, and based on which products?** Analogs
   found by description similarity (vector search) with a launch-price penalty; at week 1 the
   analog curve is rescaled to the observed first week.

Relationships that matter: `Forecast-[:REVISES]->Forecast` (across cycles),
`Forecast-[:DRIVEN_BY]->Driver-[:COMPUTED_FROM]->Source<-[:IN_SOURCE]-Change`,
`Change-[:ALTERS]->Week` (week-level lineage, ADR-0022), `Change-[:MOVED {effect}]->Forecast`
(counterfactual effect, ADR-0023), `Planner-[:MADE]->Override-[:ADJUSTS]->Forecast`,
`Forecast {kind:'cold_start'}-[:BASED_ON]->Product`.

## How it uses Relate

- **Mode:** a directory store while building (`stores/planning/`), a single `.rl` file as the
  shipped artifact (`stores/forecasttrail.rl`, committed), and `relate serve` (Bolt) when two
  processes write at once (`make writers`).
- **Why this mode:** the directory store is the fast, rebuildable working copy; the single file is
  one portable artifact anyone can open read-only; a store allows one writer process, so concurrent
  writers share it through `relate serve`.
- **What the graph models:** three layers in one graph: business (products, customers, weekly
  sales), forecast (cycles, forecasts, drivers, revisions, intervals) and cause (sources, logged
  changes, overrides, analogs). Explanations are paths across the layers.
- **Provenance and data lineage:** each driver links to the source it is computed from
  (`COMPUTED_FROM`), each logged change to the source and input weeks it altered (`IN_SOURCE`,
  `ALTERS`), so an explanation is a lineage path from a forecast to the evidence behind it.
- **Two kinds of attribution, both in the graph:** SHAP drivers (`DRIVEN_BY`) are correlational
  attributions of the model's output to its features; `MOVED` is interventional
  (counterfactual): the cycle's model refit predicts with the change's features reset to their
  pre-change values, and the relative difference is stored on the edge.
- **Relate features used:** embedded Python library, directory and `.rl` stores, read-only
  connections, parameterized Cypher (one query per file in `queries/`, never built from strings),
  vector index + `SEARCH` with property filters, transactions with retry, `relate serve` for
  concurrent writers.
- **Agent access:** the MCP server `forecasttrail-mcp` exposes the same typed tools as
  `make demo` (forecast history, explain change, FVA, planner profile, cold start, list scope and
  a guarded `run_cypher`). The tools work with **any MCP client**, not only Claude.
  **Safety:** `run_cypher` is read-only: read-only connection, write clauses rejected, row cap
  and timeout; tests prove CREATE, MERGE, SET, DELETE and DETACH DELETE are refused.

## Setup and run

Prerequisites: [uv](https://docs.astral.sh/uv/) and `make`. The Relate CLI is only needed for
`make serve` / `make writers` (`curl -sSfL https://relatedb.ai/install.sh | bash`).

```bash
git clone https://github.com/mansilla13/forecasttrail.git && cd forecasttrail
make setup     # Python 3.12 + dependencies, environment check
make demo      # no LLM, no API key; reads stores/forecasttrail.rl (committed)
make viewer    # static viewer on http://localhost:8000 (data exported from the store)
```

`make setup` ends with an environment table; "Raw dataset: todo" is expected until you run
`make data` (only needed for a full rebuild, not for the demo, the viewer or MCP).

**Any AI agent in one step:** `bash scripts/connect-ai.sh` connects Claude Code, OpenAI Codex, Grok Build and Gemini CLI (`--disconnect` to undo). Guide: [docs/mcp/agents.md](docs/mcp/agents.md). Roadmap: [docs/roadmap.md](docs/roadmap.md).

**Use it from an AI agent (MCP).** Claude Code, from the repo root:

```bash
claude mcp add --scope user forecasttrail -- uv run --directory "$PWD" forecasttrail-mcp
```

Then start `claude` from any other folder and ask, e.g., why SKU 22139's week-40 forecast changed
between cycles 2011-W36 and 2011-W37; answers come from the read-only tools.

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "forecasttrail": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/forecasttrail", "forecasttrail-mcp"]
    }
  }
}
```

The server opens the committed store read-only (`--store` or `FT_MCP_STORE` to use another).
Then ask, for example: *"Why did the forecast for SKU 22139, week 2011-W40, change between
cycles 2011-W36 and 2011-W37?"*

**Optional local planner agent (no key).** `make agent Q="..."` runs a PydanticAI agent over the
same tools with a local OpenAI-compatible model: Ollama at `http://localhost:11434/v1`, model
`qwen3:8b` (fallback `qwen3.5:latest`), thinking disabled. Anthropic or OpenAI can be chosen in
`.env` instead (see `.env.example`). `make demo`, `make writers`, the viewer and the MCP server
need no model and no key.

**Full rebuild and evaluation:**

```bash
make data      # download + clean Online Retail II -> data/processed/
make build     # base graph, 12 planning cycles, simulation, analogs -> stores/planning/
make eval      # E1-E4 + FVA -> eval/results/*.csv and eval/report.md
make export    # lean stores/forecasttrail.rl from a clean build
```

The committed store is **lean**: six properties no query, tool or viewer reads are dropped
(`BOUGHT.qty`, `BOUGHT.n_orders`, `SOLD.revenue`, `SOLD.price`, `Customer.country`,
`Theme.keywords`); `make build` produces the full store.

## What's in this repository

Start here:

1. This README.
2. `make setup && make demo`: three planner questions answered from the saved graph.
3. The viewer: `make viewer`, or the [live viewer](https://mansilla13.github.io/forecasttrail/).

Then: [docs/technical-report.md](docs/technical-report.md) for method and results,
[docs/design.md](docs/design.md) for how it is built inside.

| Path | What it is | When you'd open it |
| --- | --- | --- |
| [stores/forecasttrail.rl](stores/forecasttrail.rl) | The saved graph: one file of Relate, Neo4j's embedded graph database (committed) | Rarely by hand: `make demo` and the MCP server read it |
| [viewer/](viewer/) | Browser viewer: JSON exported from the graph, nothing to install | To explore the forecasts in a browser |
| [src/forecasttrail/](src/forecasttrail/) | The Python package: the `ft` command and the MCP server (`mcp_server.py`: lets AI assistants such as Claude call the planner tools) | To read or change the code |
| [src/forecasttrail/ingest/](src/forecasttrail/ingest/) | Downloads and cleans Online Retail II into weekly tables | To plug in your own sales data |
| [src/forecasttrail/forecast/](src/forecasttrail/forecast/) | Weekly forecasts with a likely low-high range and the factors that drove each one (LightGBM, SHAP) | To change the model |
| [src/forecasttrail/sim/](src/forecasttrail/sim/) | **Simulated** planning events: late data fixes, price changes, a new model version, planners' manual edits | To see how the simulated events are made |
| [src/forecasttrail/analog/](src/forecasttrail/analog/) | Forecasts for new products from similar past products | To forecast a product with no sales yet |
| [src/forecasttrail/agent/](src/forecasttrail/agent/) | Planner tools shared by `make demo`, the MCP server and the optional LLM agent | To add or change a tool |
| [src/forecasttrail/graph/](src/forecasttrail/graph/) | Everything that talks to Relate: connection, schema, base graph load, export | To change how the graph is written or read |
| [src/forecasttrail/experiments/](src/forecasttrail/experiments/) | The evaluation experiments that `make eval` runs | To check how a result is computed |
| [queries/](queries/) | Every graph query (Cypher, Neo4j's query language), one per file, plus expected outputs | To see how a question is asked of the graph |
| [config/settings.toml](config/settings.toml) | Paths, seeds and model settings in one file | To change a setting without touching code |
| [eval/report.md](eval/report.md) | The evaluation results; per-experiment tables in `eval/results/` | To check a number in this README |
| [docs/technical-report.md](docs/technical-report.md) ([PDF](docs/forecasttrail-technical-report.pdf)) | Method, results and limitations | To judge the results |
| [docs/design.md](docs/design.md) | The design document: graph schema, data rules, build plan | To understand the internals |
| [docs/adapting.md](docs/adapting.md) | How to swap in your own data, change log, overrides, model or LLM | To reuse ForecastTrail |
| [docs/adr/](docs/adr/) | Short decision records: what was chosen and why | When you wonder why something works this way |
| [docs/mcp/](docs/mcp/) | Config snippets for Claude Code and Claude Desktop | To use the tools from an AI agent |
| [docs/video-script.md](docs/video-script.md) | Script of the 2-minute demo video | To follow the video beat by beat |
| [docs/img/](docs/img/) | Images used by this README: screenshots, viewer GIF, logo | Rarely |
| [data/processed/](data/processed/) | The cleaned dataset as parquet tables (a columnar file format), committed | To rebuild the graph or inspect the inputs |
| [data/ground_truth/](data/ground_truth/) | **Simulated** changes and planner overrides (fixed random seed: same every run) | To see what was injected |
| [data/raw/](data/raw/) | The original download; not committed (`make data` fetches it) | Only for a full rebuild |
| [tests/](tests/) | Automated tests; `make test` needs no API key | Before you change code |
| [Makefile](Makefile) | Every command; `make help` lists them | To find how to run something |
| [pyproject.toml](pyproject.toml) | Package metadata, dependencies, tool settings | To add a dependency |
| [.github/workflows/](.github/workflows/) | CI (lint, types, tests) and the manual viewer publish | When CI fails |
| [runs/](runs/) | Reserved folder: planned, not implemented in this submission; only a README | Never: nothing uses it |

## Where the data lives

- Persistent store: `stores/forecasttrail.rl` (single file, committed); working store
  `stores/planning/` (rebuilt by `make build`, not committed).
- Processed data: `data/processed/*.parquet`; simulated ground truth: `data/ground_truth/`.
- Source: Online Retail II, Daqing Chen, UCI Machine Learning Repository, licensed
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). See `data/LICENSE` for the changes
  made.
- Simulated planners (`Planner.persona`, `data/ground_truth/overrides.csv`): a Christmas booster,
  a stockout fixer, a random tweaker and an **informed planner**, which reads realized sales
  before it overrides, so its FVA is positive by construction (ADR-0008, ADR-0011). It shows what
  FVA looks like for a planner with real private information; the other three use only data known
  at the cycle.

## Explore the full graph in Neo4j Browser

The committed store also opens in [Neo4j Browser](https://browser.neo4j.io) over Bolt, read-only.
This needs the Relate CLI, a separate install that `make setup` does not do (`relate serve` is
not in the pip package, so `uv run relate` finds only what is on your PATH). Install it with the
line under "Setup and run"; the installer puts `relate` in `~/.local/bin`, so if your shell says
"command not found", add that folder to PATH or call `~/.local/bin/relate`. The demo, viewer and
MCP server do not need it.

```bash
relate serve --database stores/forecasttrail.rl --read-only --bolt 7687 --auth neo4j:<choose-a-password>
```

Open https://browser.neo4j.io, connect to `bolt://localhost:7687` as `neo4j` with the password you
chose. Writes are refused (read-only). Relate doesn't ship APOC: the Browser may show an
`apoc.meta.stats` error from its sidebar; it's harmless. Stop the server with Ctrl+C. (On WSL,
if `localhost` does not reach it from Windows, add `--host 0.0.0.0` and connect to the WSL IP;
that exposes plaintext Bolt to your network.)

Schema overview:

```cypher
CALL db.schema.visualization()
```

![Graph schema in Neo4j Browser](docs/img/browser_schema.png)

One forecast's provenance: SKU 22139's week-40 forecast from cycle 2011-W37, its drivers, the
data source they read, the simulated change with a measured effect on it (MOVED), and the
forecast it revises. Node captions show the cycle. To see the values, run the table query below;
the image shows both frames together.

```cypher
MATCH (f:Forecast {sku:'22139', target_week:'2011-W40'})
WHERE f.cycle IN ['2011-W36','2011-W37']
RETURN f.cycle AS cycle, round(f.value, 1) AS forecast
ORDER BY cycle
```

```cypher
MATCH path = (f:Forecast {sku:'22139', target_week:'2011-W40', cycle:'2011-W37'})-[:DRIVEN_BY]->(:Driver)-[:COMPUTED_FROM]->(:Source)<-[:IN_SOURCE]-(c:Change)
MATCH m = (c)-[:MOVED]->(f)
OPTIONAL MATCH r = (f)-[:REVISES]->(:Forecast)
RETURN path, m, r
```

![SKU 22139: forecast values and provenance path in Neo4j Browser](docs/img/browser_22139.png)

FVA by simulated planner (the query in `queries/fva/by_planner.cypher`). In the Browser it returns
exactly the `eval/report.md` values (-5.09, -4.35, -1.49, 66.19):

```cypher
MATCH (pl:Planner)-[:MADE]->(o:Override)-[:ADJUSTS]->(f:Forecast)-[:FOR]->(p:Product)
MATCH (f)-[:TARGETS]->(w:Week)
OPTIONAL MATCH (p)-[s:SOLD]->(w)
WITH pl.name AS planner, o.reason AS reason, f.value AS value, o.delta_pct AS delta_pct,
     coalesce(s.qty, 0) AS qty
WITH planner, reason,
     abs(value - qty) AS err_model,
     abs(value * (1 + delta_pct) - qty) AS err_final
RETURN planner, reason, count(*) AS n,
       avg(err_model) AS mae_model, avg(err_final) AS mae_final,
       avg(err_model) - avg(err_final) AS fva
ORDER BY fva, planner, reason
```

## Adapting ForecastTrail to your data

[docs/adapting.md](docs/adapting.md) covers swapping in your own pieces: a new dataset (the
canonical parquet tables the ingest adapter must write), a real change log (Change, ALTERS and
MOVED), real planner overrides and FVA, a different forecasting model (attribution, feature
lineage, counterfactuals, intervals), and a different agent or LLM. It also lists the coupling
to Online Retail II that remains outside `ingest/` and `config/`.

## Results

Every number below comes from [`eval/report.md`](eval/report.md) (written by `make eval`; a test
checks that each one appears there). Brackets are 95% bootstrap CIs. Negative results are kept.
E3a scores explanations against simulated (injected) changes with known ground truth; FVA scores
simulated planner personas.
Method, tables and limitations in one place: the technical report
([PDF](docs/forecasttrail-technical-report.pdf), [Markdown](docs/technical-report.md)).

| Question | Result | Verdict |
| --- | --- | --- |
| E1: is the model sound? (rolling-origin backtest, 12 cycles × 300 SKUs) | LightGBM WAPE 0.650 [0.613, 0.695] vs seasonal naive 0.966; Croston 0.618 [0.575, 0.669] is more accurate (dWAPE vs LightGBM -0.032 [-0.048, -0.015]) | sound, **not** better than simple baselines |
| E1: are the cycle intervals calibrated? (p10-p90, nominal 80% prediction interval for actual sales) | measured coverage 0.804 [0.786, 0.821] vs nominal 0.80 | calibrated |
| E2: does a graph feature improve accuracy? (`theme_momentum` ablation) | dWAPE -0.0026 [-0.0145, 0.0069] | no |
| E3a: are explanations right? data revisions, material changes | top-1 0.965 [0.912, 1.000] | named top-1 (source-level linkage; also blames no-op decoys, next rows) |
| E3a: price changes, material changes | top-1 0.422 [0.200, 0.644] | weak |
| E3a: model changes | top-1 0.990; detection is by construction (the `base_value` row) | by construction |
| E3a: false attribution on no-op decoy revisions | 0.890 [0.803, 0.960] | known limit of source-level matching |
| E3a, week-level lineage (pre-registered, ADR-0022) | decoy false attribution 0.890 → 0.000 (by construction), but material data-revision top-1 0.965 → 0.781, a drop of 0.184 > the 0.10 limit | **failed**; source-level explainer stays the default |
| FVA: do simulated overrides help? | Christmas booster -5.09 [-11.83, 0.91], stockout fixer -4.35 [-9.24, 0.86], random tweaker -1.49 [-6.97, 2.62]; informed planner 66.19 (by construction) | no persona that uses only known data helped |
| E4 day 0: analogs vs vector-only search | WAPE minus analog 0.070 [0.017, 0.147] | price penalty helps |
| E4 day 0: analogs vs theme average | WAPE minus analog -0.014 [-0.065, 0.028] | tie |
| E4 week 1: analogs vs both baselines, 8-week total error | theme average 0.077 [0.040, 0.125], vector-only 0.043 [0.017, 0.073] | analogs better |
| E4 week 1: weekly-curve WAPE | minus analog 0.025 [-0.004, 0.052] and 0.007 [-0.015, 0.028] | tie |

**Notes on the results.** We report what didn't work: graph features didn't improve accuracy,
and stricter lineage failed its pre-registered test. The graph's value is auditability, and we
measured it.

- **How explanations are tested.** Negative controls: planted no-op fake changes (decoys) that
  should never be blamed. Pre-registration: the week-level lineage arm and its pass/fail limits
  were fixed in ADR-0022 before rescoring. Overrides are scored by Forecast Value Added (FVA).

- **Graph and accuracy.** We tested three graph-derived accuracy signals: theme momentum (E2),
  shared themes for analogs, early-customer overlap. None improved accuracy on this data (the
  theme bonus and the customer-graph weight both got zero weight in validation tuning). The
  graph's role here is explanation, lineage and override evaluation (E3, FVA), and leakage-safe
  retrieval.
- **Day-0 sensitivity** (pre-committed in ADR-0005): forcing the theme (graph) bonus on at the
  smallest nonzero grid weight changes nothing measurable against the tuned method (WAPE
  difference 0.011 [-0.014, 0.034]) and still beats vector-only search (-0.059 [-0.130, -0.009])
  because the price penalty stays; the method is unchanged.
- **Cold start is hard.** Weeks 2-8 WAPE improves from 0.894 at day 0 to 0.803 at week 1, but
  absolute errors stay high, and the baselines are no better.
- **Intervals.** Cycle forecasts carry split-conformal 80% intervals (measured coverage 0.804
  [0.786, 0.821] on the E1 backtest; per horizon 0.797 to 0.814), p10-p90 (ADR-0007): a
  nominal 80% prediction interval for actual sales (not a confidence interval). Cold-start bands
  are empirical percentile multipliers from validation launches (ADR-0010), not conformal, and conservative: test coverage 0.94 (day 0) and 0.95 (week 1).
- **Explanations are only as reliable as the change log.** Week-level lineage removes decoys that
  claim weeks no feature reads, but 50 decoys that claim a week a moving driver reads were still
  named top-1 in 0.583 of pairs: lineage can check that a logged change touches what the model
  reads, not that the data really changed.

**Limitations** (details and what it would take in [`docs/adapting.md`](docs/adapting.md)):

- The change log is generated by the simulation; there is no loader for a real change log yet.
- Forecasts are stored only for weeks inside the data, so forecasting past its last week needs
  calendar nodes for future weeks.
- FVA counts a week without sales as 0 units sold, which is right for history but would score
  overrides on future weeks against zero.

## Agent with and without the graph (one worked example)

Same agent (Claude Code), same question, three levels of context. **A single example, not a
measurement**; all changes involved are simulated. Full answers and method:
[docs/agent-comparison.md](docs/agent-comparison.md).

| Context | SKU 22139: why did the week-40 forecast nearly double? | SKU 21913: why did the week-35 forecast rise? |
| --- | --- | --- |
| No data | Declined: no data, no guess | Declined: no data, no guess |
| Flat tables (sales, forecasts, change log) | Blamed the late order for the whole rise, and misread the sales table (counted the revision twice) | Named the price cut as "most likely", couldn't measure it, and wrongly said recent sales played no part |
| The graph (read-only MCP tools) | Measured effect of the order: ×1.37 of the ×1.94 rise; `sku_age` doesn't read the revised weeks, so its part isn't blamed on the order | Measured effect of the price cut: ×1.34; recent sales also added ×1.17; the factors multiply to the total |

With flat tables an agent can find the *likely* cause. The graph adds what makes it auditable: the
measured effect of each change, which drivers actually read the changed data, and what the data
already contains.

## Development notes

- `make check` runs lint, types and the fast tests (what CI runs); `make check-full` adds the slow
  tests (a full eval on a built store, then a check that the build fingerprint is unchanged).
- The "tests passing: N+" badge is a floor of the tests CI reports as passed on a clean checkout; CI fails
  if its passed count drops below it (`python -m forecasttrail.check_test_badge`).
- `make viewer-gif` (README images) needs a headless Chromium once:
  `uv run playwright install chromium` (`make browser` installs the smaller headless shell).
  playwright is a dev dependency; `make demo`, the viewer and the MCP server don't need it.
- `make report-pdf` renders `docs/technical-report.md` to
  `docs/forecasttrail-technical-report.pdf` (markdown-it-py + the same headless Chromium).
- The viewer is published as a static site from `viewer/` by `.github/workflows/pages.yml`
  (manual run; nothing outside `viewer/` is served, and it makes no external requests).
- Decisions are recorded in [`docs/adr/`](docs/adr/); the design is in
  [`docs/design.md`](docs/design.md).

## How this was built (AI use, rules §3-4)

I designed ForecastTrail and made every design and scope decision. I used Claude (Anthropic) as an AI assistant under my direction: in chat to discuss options, and through Claude Code to implement, test and document the code. Every result was checked against its source by automated tests and by my review.

My role: defining scope and acceptance criteria, making the modeling and data decisions
(recorded in `docs/adr/`), pre-registering the evaluation criteria before results, and gating
every package through automated tests and an independent automated (Claude Code) review step
before merging. Several issues caught in review changed the design: forecast-set leakage,
a date-type mismatch that
silently broke vector search, week-2 information leaking into week-1 forecasts, and a
validation/test overlap fixed with a purge gap.

**LLM use at runtime (rules §4):** none is required. `make demo`, the viewer and the MCP tools
run named Cypher queries only. The optional planner agent defaults to a local model (Ollama,
`qwen3:8b`); judges with keys can choose Anthropic or OpenAI in `.env`. The primary AI-agent path
is `forecasttrail-mcp` with any MCP client (Claude Code or Claude Desktop shown above).

AI tools: Claude (chat, to discuss options), Claude Code (implementation, tests, documentation,
automated review steps), both under my direction.
Third-party: pandas, pyarrow, LightGBM (with its built-in TreeSHAP contributions), statsforecast, fastembed
(BAAI/bge-small-en-v1.5), PydanticAI, MCP SDK, neo4j Python driver, Rich, Typer.
Vendored: Cytoscape.js 3.30.2 (MIT, `viewer/vendor/cytoscape.min.js`, license in
`viewer/vendor/cytoscape.LICENSE`), used by the static viewer.
Logo lettering outlined from Space Grotesk (© The Space Grotesk Project Authors) and Inter
(© The Inter Project Authors), SIL Open Font License 1.1. No font files are shipped.

## License

Code: MIT (see `LICENSE`). Data: CC BY 4.0 (see `data/LICENSE`).
