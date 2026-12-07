# ADR-0013: Agent tool runtime (guarded run_cypher, one graph thread, idempotent overrides)

- Status: proposed
- Date: 2026-12-05

## Context
WP7 exposes graph tools to an LLM (PydanticAI) and to MCP clients. Three facts shape how:
Relate connections are thread-affine, and PydanticAI runs sync tools on AnyIO worker threads
(checked on pydantic-ai 2.78); `run_cypher` runs LLM-written Cypher; `record_override` may be
retried after a write conflict, or called twice by an LLM.

## Options
1. Open a connection per tool call; filter run_cypher with a keyword regex; CREATE overrides.
2. One connection on one dedicated thread; layered run_cypher guard; MERGE on a deterministic id.

## Decision
Option 2.
- `agent.worker.GraphWorker` owns one connection (and the embedder) on a single-thread executor;
  agents, the MCP server and the replay player submit tool calls to it (sync or async).
- `run_cypher` is guarded by (a) a Cypher tokenizer that ignores comments and string literals and
  rejects write/admin keywords, non-allowlisted procedure CALLs, `USE`, `EXPLAIN`/`PROFILE` and
  multiple statements; (b) Relate's `EXPLAIN` plan: `query_type` must be `'r'` and no write,
  LOAD CSV or USE operator may appear; (c) a `read_only=True` connection on store paths, and for
  `:memory:` a transaction that is always rolled back. Row cap and timeout from `[agent]`.
  Relate plans every `CALL { }` subquery as `'rw'`, so read-only subqueries are refused too.
- `record_override` MERGEs `Override {id: 'ovr:' + planner + ':' + forecast id}` on the
  latest-cycle statistical forecast: one Override per planner and forecast; repeating the call
  updates delta and reason and never adds a second ADJUSTS or MADE. On the override agent the
  planner comes from the run's deps, not from the model.

## Consequences
- No connection pool: tool calls on one store run one at a time (fine for one planner session).
- The guard rejects some harmless text (a map key named like a keyword, read-only subqueries).
- A planner who wants two different overrides on the same forecast replaces the first one
  (last write wins); the history of override edits is not kept.

## Amendment (WP7b, 2026-12-07)

**record_override target (decision).** Intended: an override goes on the forecast of the highest
cycle that forecasts the week, which is the forecast that is current at commit time. In normal
use that is the latest cycle; while a new cycle is still being written (two writers through
`relate serve`), the previous cycle's forecast is the current one, and adjusting it is what the
planner saw. New guard: the week must be after the latest cycle's week (`target_week >
max(Cycle.id)`). A week at or before it is in progress or past (actuals known), so an override
there would be a hindsight edit of an old cycle and would inflate FVA. Out-of-range calls return
no row, and the tool says so. Measured by `make writers` on the full store: 12 overrides on the
new cycle, 3 on the previous one (the new forecast had not been written yet), 1 with no open
forecast.

**run_cypher only on read-only workers.** relate.Connection does not expose read_only, so
`GraphWorker` / `ToolEnv` carry a `read_only` flag set by the opener. `call_tool` refuses
run_cypher on any other env. The planner agent (`run_planner`) and the MCP server
(`build_server`) refuse a worker that is not read-only. Finding on relate-db 1.5.0: a read-only
connection accepts a write inside an explicit transaction and refuses it only at commit, so
run_cypher on a read-only env runs in auto-commit mode, where the write is refused at once with
WriteOnReadOnlyAccessDatabase. Tests: each of CREATE, MERGE, SET, DELETE and DETACH DELETE
fails with a clear error and leaves node/relationship counts, a property checksum and the store
files unchanged, with and without the Cypher guard.

**Providers and front ends.** The model comes from settings `[llm]`, by default a local Ollama
(OpenAI-compatible) endpoint with qwen3:8b; Anthropic or OpenAI can be set in .env. Thinking is
turned off, and `<think>` blocks are stripped from answers and tool-argument strings.
`make demo`, the `ft` tool commands, the MCP server and `make writers` (with a scripted,
simulated override writer) use no LLM. The explain tool has a version selector: `[agent]
explain_default_version` plus the `explain_queries` mapping.
