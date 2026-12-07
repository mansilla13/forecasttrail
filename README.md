# ForecastTrail

A planning graph where every forecast explains itself, built on Relate by Neo4j.

> Status: scaffold (WP0). Sections marked _TODO_ are filled as work packages land.
> Numbers in this README are produced by `make eval` and must never be typed by hand.

## Use case

Demand planners at a B2B distributor re-forecast every week and spend much of the cycle
explaining why numbers moved. ForecastTrail answers three questions with paths in a graph:

1. **Why did this forecast change since last week?** Forecast → drivers (SHAP) → data source →
   logged change (a late wholesale order, a price change, a planner override).
2. **Which overrides actually helped?** Forecast value added (FVA) per planner and reason.
3. **What will this new product sell in its first 8 weeks, and based on which products?**
   Analogs found by description similarity (vector search) and early-customer overlap (graph).
   (Relate's cosine `SEARCH` score is `(1 + cos) / 2`, so unrelated products score 0.5; analog
   weights use the raw cosine `2 * score - 1`, clipped at 0. See ADR-0005.)

Relationships that matter: `Forecast-[:REVISES]->Forecast` (across cycles),
`Forecast-[:DRIVEN_BY]->Driver-[:COMPUTED_FROM]->Source<-[:IN_SOURCE]-Change`,
`Planner-[:MADE]->Override-[:ADJUSTS]->Forecast`, `Customer-[:BOUGHT]->Product`,
`Forecast {kind:'cold_start'}-[:BASED_ON]->Product`.

## How it uses Relate

- **Mode:** directory while working (`stores/planning/`), single file as the shipped artifact
  (`stores/forecasttrail.rl`), served (`relate serve`, Bolt + MCP) when several agents write at once.
- **Why this mode:** the directory store has a write-ahead log, can be followed live and served;
  a single file is one portable artifact judges can open; a store allows one writer process,
  so concurrent agents share it through `relate serve`.
- **What the graph models:** three layers in one graph — business (products, customers, weekly
  sales), forecast (cycles, forecasts, drivers, revisions) and cause (sources, changes, overrides,
  analogs). Explanations are paths across the layers.

Relate capabilities used: embedded Python library, directory and `.rl` stores, Cypher with
quantified path patterns, vector index + `SEARCH` with filters, Arrow export, transactions,
`relate serve` (Bolt, MCP), WebAssembly viewer. _TODO: confirm each after WP7/WP8._

## Setup and run

Prerequisites: [uv](https://docs.astral.sh/uv/), `make`, and the Relate CLI
(`curl -sSfL https://relatedb.ai/install.sh | bash`; only needed for `serve`/`clone`).

```bash
git clone <this repo> && cd forecasttrail
make setup     # installs Python 3.12 + dependencies, checks the environment
make demo      # no LLM, no API key: explained forecast change, FVA, cold start from the committed store
```

Full rebuild and evaluation:

```bash
make data      # download + clean Online Retail II
make build     # base graph, 12 planning cycles, analogs -> stores/planning/
make export    # -> stores/forecasttrail.rl
make eval      # writes eval/report.md
```

LLM features (`make agent`, `make eval-llm`) use **Anthropic `claude-sonnet-5-5`** by default.
Copy `.env.example` to `.env` and set `ANTHROPIC_API_KEY` (or set `FT_LLM_PROVIDER=openai` and
`OPENAI_API_KEY`). No keys are committed.

## Where the data lives

- Persistent store: `stores/forecasttrail.rl` (single file, committed). _TODO: WP8._
- Processed data: `data/processed/*.parquet`; injected ground truth: `data/ground_truth/`.
- Source: Online Retail II, Daqing Chen, UCI Machine Learning Repository, licensed
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). See `data/LICENSE` for the changes made.
  Planning events (data revisions, price changes, planner overrides) are **simulated** by this
  project and labeled as such.
- Simulated planners (`Planner.persona`, `data/ground_truth/overrides.csv`): a Christmas booster,
  a stockout fixer, a random tweaker and an **informed planner**. The informed planner is
  simulated, informed by future outcomes; positive FVA by construction: it only adjusts forecasts
  that the realized sales beat by a wide margin, and moves them part of the way toward the
  actual. It shows what FVA looks like for a planner with real private information; the other
  three use only data known at the cycle (see ADR-0008 and ADR-0011).

---

## Results

_TODO: tables from `eval/report.md` (E1 model accuracy, E2 graph-feature ablation,
E3 explanation accuracy, E4 cold-start accuracy, FVA)._

## Project layout

See `CLAUDE.md` for conventions and the work-package map. Decisions are recorded in `docs/adr/`.

## Tools and AI use (rules §3, §4)
## How this was built (AI use, per rules §3–4)

I own the problem framing, dataset choice, design decisions and evaluation protocol. I used
Claude (Anthropic) as a design partner for brainstorming and drafting the technical design, and Claude Code as an AI coding agent to implement it, one work package at a time.

My role: defining scope and acceptance criteria, making the modeling and data decisions
(recorded in `docs/adr/`), and gating every package through automated tests and an independent
review step before merging. Several issues caught in review changed the design: forecast-set
leakage, a date-type mismatch that silently broke vector search, week-2 information leaking into
week-1 forecasts, and a validation/test overlap fixed with a purge gap.

AI tools: Claude (design), Claude Code (implementation, tests, reviews).
Third-party: pandas, pyarrow, LightGBM, mlforecast, statsforecast, SHAP, fastembed
(BAAI/bge-small-en-v1.5), PydanticAI, MCP SDK, neo4j Python driver.
Vendored: Cytoscape.js 3.30.2 (MIT, `viewer/vendor/cytoscape.min.js`, license in
`viewer/vendor/cytoscape.LICENSE`), used by the static viewer.


## License

Code: MIT (see `LICENSE`). Data: CC BY 4.0 (see `data/LICENSE`).
