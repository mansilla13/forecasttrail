# Devpost submission text

Numbers come from `eval/report.md` or `viewer/data/*.json` (checked by
`tests/test_submission_numbers.py`). Paste each section into the matching Devpost field.

## Tagline

Auditable forecasting: a demand-planning graph on Relate where every forecast explains itself.


**Agent with vs. without the graph** (one worked example, same agent, not a measurement): with flat tables the agent found the likely cause but blamed it for the whole rise, and counted a +52% sales revision twice because nothing in a table says the stored weeks were already revised. With the graph it reported the change's measured effect (×1.37) and which drivers actually read the revised weeks. Details: https://github.com/mansilla13/forecasttrail/blob/main/docs/agent-comparison.md

## Links

- ▶ Watch the 2-minute demo: https://youtu.be/DMrKH8nCiLk
- Live viewer: https://mansilla13.github.io/forecasttrail/
- Code: https://github.com/mansilla13/forecasttrail
- Technical report (PDF): https://github.com/mansilla13/forecasttrail/blob/main/docs/forecasttrail-technical-report.pdf

## Inspiration

Demand planners re-forecast every week and spend much of the cycle answering one question: why did
the number move? The answer is spread across model internals, data feeds, change logs and
planners' spreadsheets. A graph can hold all of it in one place, so the explanation becomes a
path you can walk and test: auditable forecasting.

Gartner predicts only 5% of organizations will make at least 10% of supply chain planning decisions autonomously by 2030, and 84% of CSCOs expect agents to affect less than 10% of COGS, so planners stay in the loop and need to understand their forecasts. ([Gartner press release](https://www.gartner.com/en/newsroom/press-releases/2026-09-24-gartner-predicts-only-5-percent-of-organizations-will-make-at-least-10-percent-of-supply-chain-planning-decisions-autonomously-by-2030), [Gartner article](https://www.gartner.com/en/articles/supply-chain-planning-talent-readiness))

## What it does

ForecastTrail stores twelve weekly planning cycles of an online wholesaler (Online Retail II,
CC BY 4.0) as one Relate graph. Forecasts link to their SHAP drivers, the data sources the drivers
read (data lineage and provenance), logged changes and planner overrides. It answers three
questions:

- **Why did this forecast change?** A Cypher-only explainer walks forecast → drivers → source →
  logged change and shows each change once with its measured counterfactual effect, e.g. a
  simulated late order that moved SKU 22139's forecast by ×1.37. SHAP drivers are correlational
  attributions; the effect is interventional: the cycle's model refit predicts with the change's
  features reset.
- **Which overrides helped?** Forecast Value Added (FVA) per planner and reason; a simulated +20%
  Christmas override on that product's week-40 forecast (cycle 2011-W38) cost 15.1
  units.
- **What will a new product sell?** Analog products found by vector search with a launch-price
  penalty, rescaled after the first week.

The same questions are exposed as MCP tools (`forecasttrail-mcp`) that work with any MCP client,
answered by `make demo` with no LLM and no API key, and drawn by a static browser viewer.

## How we built it

- Relate (embedded Python library) as the only store: a directory store while building, a single
  committed `.rl` file as the shipped artifact, `relate serve` when two writers run at once.
- One parameterized Cypher query per file; agent input reaches queries only as parameters; the free-form
  `run_cypher` tool is guarded read-only and tested against every write clause.
- LightGBM per planning cycle with split-conformal 80% intervals (p10-p90, measured coverage
  0.804) and exact
  TreeSHAP drivers; fastembed embeddings in a Relate vector index for analog search, with
  cold-start bands from empirical percentile multipliers.
- Planning events (data revisions, price changes, a model bump, four planner personas) are
  simulated with known ground truth, so the explanations can be scored, and labeled simulated
  everywhere.
- I designed ForecastTrail and made every design and scope decision. I used Claude (Anthropic)
  as an AI assistant under my direction: in chat to discuss options, and through Claude Code to
  implement, test and document the code, one work package at a time. Every result was checked
  against its source by automated tests and by my review; decisions in ADRs, evaluation
  criteria pre-registered before results.

## Challenges we ran into

- Making explanations testable: we injected changes with known effects and planted no-op fake
  changes as negative controls.
  The source-level explainer names the right data revision as top cause in 0.965 of material
  cases, but is fooled by 0.890 of no-op decoy revisions.
- A week-level lineage version removes those decoys (0.890 → 0.000; it still names decoys on weeks the model reads in 0.583 of pairs) but drops material hits from
  0.965 to 0.781, so it failed its pre-registered limit and is not the default. We kept the result.
- Leakage: forecast-set leakage, week-2 data leaking into week-1 cold-start forecasts and a
  validation/test overlap were caught in review and fixed.

## Accomplishments that we're proud of

- Every number in the README is generated by `make eval` and checked by a test.
- Each named change carries its measured counterfactual effect, stored as a graph edge.
- A judge can `git clone` and `make demo` without a key.

## What we learned

We report what didn't work: graph features didn't improve accuracy, and stricter lineage failed its pre-registered test. The graph's value is auditability, and we measured it.


- Graph-derived accuracy signals did not help on this data: removing theme momentum changed WAPE
  by -0.0026 [-0.0145, 0.0069], and shared themes for analogs and early-customer overlap both got
  zero weight in validation tuning. The graph earns its place through explanation, lineage and
  override evaluation.
- Honest baselines matter: our LightGBM (WAPE 0.650) is less accurate than Croston (0.618).
- Explanations are only as reliable as the change log.

## What's next

Per-cycle counterfactual refits so each change's effect is measured on the exact forecast being
explained, calibrated cold-start intervals (test coverage 0.94 against a nominal 0.80), and live
change feeds through `relate serve`.

## Built with

relate (Relate by Neo4j), python, cypher, lightgbm, statsforecast, fastembed,
pydantic-ai, mcp, cytoscape.js, uv
