# WP7b progress (agent integration)

Worktree `../ft-wp7b`, branch `wp7b` (from main c01edc1), store `FT_STORE=stores/tmp/wp7b`.
Log, newest milestone last. A resumed run continues from the "Next" line of the last milestone.

## Plan (2026-12-07)

1. run_cypher: read-only GraphWorker/ToolEnv flag enforced for run_cypher; reject row_cap /
   timeout_s <= 0; clamp test; write-statement proof test (counts + property checksum).
2. record_override: decision (highest cycle that forecasts the week, plus no override on a week
   that is not after the latest cycle) -> ADR-0013 amendment, query + tests.
3. Replay: recorded embeddings for find_analogs(description=...); `ft demo` exit 0 with no
   sessions / no store; `ft record` (needs a key; tested with FunctionModel); `ft agent`.
4. Prompt: base_value row; explain query name as one constant (WP5.3 switch = one line).
5. MCP: `forecasttrail-mcp` console script; tested config snippets in docs/mcp/.
6. `ft writers` / `make writers`: two-writer demo through `relate serve` on a scratch copy.
7. make check, @cli, docs.

## Milestones

### 2026-12-07 scope change (owner, via coordinator)

The owner has no API key and will not get one. Replaces the replay/recording part of the brief:
- `make demo` uses no LLM and no recordings: it runs the planner tools directly (history,
  explain_change, FVA by planner with personas, cold-start forecast with analogs) for the demo
  SKU/week from `[demo]` in settings.toml (WP8 picks: 22139 / 2011-W40, cycles W36 -> W37,
  cold start 23167). The replay recorder/player (agent/replay.py, tests/test_replay.py,
  tests/fixtures/replay, runs/replay, paths.replay_dir) is removed: only the old demo and its own
  tests used it. The carried "replay of find_analogs(description=...) loads fastembed" item is
  moot (the demo never embeds text).
- Planner/override agent providers: default Ollama (OpenAI-compatible local endpoint, base URL and
  model in `[llm]`), optional Anthropic / OpenAI via .env (FT_LLM_PROVIDER, FT_LLM_MODEL, keys).
  Tests use TestModel/FunctionModel only.
- MCP `forecasttrail-mcp` is the primary AI-agent path: console script, Claude Code + Desktop
  snippets, start + list-tools test.
- `make writers` runs with no LLM: the override writer is the scripted simulated persona
  (record_override over Bolt) concurrent with the cycle runner.
- E3b/E3c not mine.

Baseline finding: the store copy `stores/tmp/wp7b` lacked `.relate.lock` / `.relate.writer`, so
every read-only open failed ("read-only open requires an existing database"; 39 errors in the
baseline `make check`). Copied the two marker files from the canonical store (read-only use of
the canonical store); opens fine now (29,310 nodes).

Done so far: ToolEnv/GraphWorker `read_only` flag (run_cypher refuses a non-read-only env),
row_cap/timeout_s <= 0 rejected; record_override hindsight guard in the query.
Next: remove replay, new demo, providers, MCP script, writers, tests, docs.

### 2026-12-07 milestone 2: code in place (tests next)

Owner update (local model): default `qwen3:8b` at http://localhost:11434/v1, fallback
`qwen3.5:latest` ([llm] in settings); `thinking = false` (PydanticAI `ModelSettings(thinking=False)`)
plus `strip_think` on answers and tool-argument strings; `make agent-smoke` / `ft agent-smoke`
(manual, not in check/CI).

Code: agent/llm.py (provider resolution, build_model, strip_think), agent/ask.py (`ft agent`,
`ft agent-smoke`), agent/demo.py (tool-based demo, [demo] picks), agent/serve.py (relate serve
context manager), agent/writers.py (`ft writers`), queries/agent/check_*.cypher (5 invariant
queries), record_override hindsight guard, MCP titles/descriptions + `forecasttrail-mcp` script,
Makefile targets demo/agent/agent-smoke/mcp/writers.

Runs on stores/tmp/wp7b: `ft demo` exit 0 (1.4 s). `ft writers`: 2011-W42 planned with the real
cycle code (1,200 forecasts, 301 tx) + 16 simulated persona overrides; PASS, 0 retries,
0 abandoned; overrides landed 12 on W42, 3 on W41 (W42 forecast not yet written), 1 none
(week only in W42); ~77 s, mostly the plan step (features + LightGBM).
Next: tests (agents/llm/think, run_cypher proof, demo, MCP, smoke, writers, record_override
guard, goldens), docs (README, .env.example, ADR-0013 amendment, plan §3 rows), make check, @cli.

### 2026-12-07 owner additions (list_scope, tool CLI, out-of-scope messages)

- `list_scope` planner tool + MCP tool + `ft scope` (paged lists, `[agent] scope_page_size = 50`,
  PageInfo.truncated / next_offset): forecast SKUs, cycles, horizons, target-week range, launch
  products validation/test (settings [scope] windows, `cold_start` flag: only test launches have
  cold-start forecasts), planners (simulated). Queries: agent/scope_summary, agent/scope_skus,
  agent/scope_launches, agent/sku_scope (+ sim/planners reused).
- CLI mirrors of every read tool through `GraphWorker.call_tool` (agent/commands.py): `ft scope`,
  `ft cycles`, `ft history`, `ft explain --from --to`, `ft fva --by`, `ft analogs`,
  `ft cold-start`, `ft cypher`.
- ScopeError (a ToolError): unknown SKU, SKU not in the forecast set, launch SKU asked for a
  statistical forecast (and the reverse), malformed / unknown week or cycle, cycle that does not
  forecast the week, bad mode, empty analog list; the message names the scope and says
  "call list_scope" (CLI: "run `ft scope`", exit 1).
Checked by hand on stores/tmp/wp7b (outputs fine). Next: tests, docs, make check, @cli.

### 2026-12-07 milestone 3: tests green; explain version selector

- Relate finding (relate-db 1.5.0): a `read_only=True` connection lets a write run inside an
  explicit transaction (autocommit=False) and refuses it only at commit
  (WriteOnReadOnlyAccessDatabase); in auto-commit it is refused at once. run_cypher therefore
  runs auto-commit on read-only envs (refused immediately, clear error), rollback-only
  transaction otherwise (':memory:' tests). Nothing could persist either way.
- Owner addition: explain version selector. `[agent] explain_default_version = "v1"`,
  `explain_queries = { v1 = "explain/change" }`; `version` on the tool, agent tool, MCP tool and
  `ft explain --version`; v2 -> "explain version v2 is not available in this build". Enabling
  v2 = add queries/explain/change_lineage.cypher + `v2 = "explain/change_lineage"`; switching
  the default = one config line. DriverChange.change_effects (nullable, not implemented) leaves
  room for (Change)-[:MOVED {effect}]->(Forecast). Test: every entry point reads the default.
- Tests: tests/test_wp7b_agent.py, tests/test_wp7b_cli.py, tests/test_wp7b_goldens.py (17
  goldens queries/golden/agent_*.json), params_wp7b.py, fixtures/plugin_wp7b.py;
  test_two_writers.py uses agent/serve.serve_store + new @cli `ft writers` test.
- `make check` (before the version selector): 588 passed, 4 skipped, 3 deselected.
Next: docs (.env.example, README line, runs/README, ADR-0013 amendment), final make check, @cli,
agent-smoke against the local Ollama (answers on localhost; read-only tools only).

### 2026-12-07 final

- `FT_STORE=stores/tmp/wp7b make check`: ruff + format + pyright clean; 590 passed, 4 skipped
  (the export tests, no `.rl`), 3 deselected (@cli).
- `uv run pytest -m cli -s`: 3 passed (96.5 s). Two writers disjoint: 0 conflicts retried,
  0 abandoned. Hot counter: 7 retried, 0 abandoned, WriterRun commits 600. `ft writers` on
  the full store: PASS.
- `make writers` (FT_STORE=stores/tmp/wp7b): PASS. Cycle runner 301 tx, override writer 16 tx,
  0 retries, 0 abandoned. Overrides landed: 12 on W42, 3 on W41, 1 with no open forecast.
- `make agent-smoke` against the local Ollama (qwen3:8b, read-only tools): PASS. One
  forecast_history call with valid arguments, and a correct answer.
- `make demo` with FT_STORE=stores/tmp/wp7b: exit 0 (about 1.4 s).
Done; the report goes to the orchestrator.
