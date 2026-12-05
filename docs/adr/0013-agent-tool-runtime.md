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
