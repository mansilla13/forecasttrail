# Track C progress (WP7a, agent groundwork on the fixture store)

## Milestones (running log)

- 2026-12-05: tools, run_cypher guard, record_override, PydanticAI wiring, replay + `ft demo`,
  MCP server and the two-writer `@cli` test are written; their tests pass. Left: pyright
  cleanup, WASM spike, `make check`, final write-up.
- 2026-12-05: pyright/ruff clean. `make check` (FT_STORE=stores/tmp/track-c, COLUMNS=200):
  279 passed, 8 skipped. Without a wide terminal one pre-existing SEAM test fails
  (test_seam::test_cli_build_later_step_needs_store: rich wraps a long tmp path; fails on
  3dfe760 too). Next: WASM spike.
- 2026-12-05: WASM spike done (result below). Next: final write-up.

## WP7a summary (2026-12-05)

### Done
- `src/forecasttrail/agent/tools.py`: typed tools (pydantic return models), each over one named
  query via `graph.run_query`; `call_tool(env, name, args, allowed=...)` dispatch (default set =
  read-only planner tools).
  - `list_cycles(conn) -> CycleList` (agent/list_cycles)
  - `forecast_history(conn, sku, target_week) -> ForecastHistory` (explain/history)
  - `explain_change(conn, sku, target_week, cycle_from, cycle_to) -> ChangeExplanation` (explain/change)
  - `fva_report(conn, group_by="planner"|"reason") -> FvaReport` (fva/by_planner, re-grouped
    exactly in Python: n-weighted MAE)
  - `find_analogs(conn, sku=None, description=None, mode="day0"|"week1", *, launch=None,
    embed=None) -> AnalogResult` (analog/day0, analog/week1, agent/analogs_by_text; plus the
    agent/product lookup for the launch date). The embedder is injected; default is
    `analog.embed_descriptions`, imported lazily.
  - `cold_start_forecast(conn, sku) -> ColdStartForecast` (agent/cold_start)
  - `run_cypher(conn, query, *, row_cap=None, timeout_s=None) -> CypherResult`
  - override agent reads: `latest_forecasts(conn, planner)`, `planner_profile(conn, planner)`
  - `record_override(conn, sku, target_week, delta_pct, reason, planner, *, stats=None) ->
    OverrideRecord`: the only write; one transaction under `with_retry` + `RetryStats`;
    deterministic id `ovr:<planner>:<forecast id>`; delta_pct is a fraction bounded by `[agent]`.
- `agent/cypher_guard.py`: tokenizer + EXPLAIN plan check (ADR-0013).
- `agent/worker.py`: `GraphWorker`, one connection on one thread (sync and async calls).
- `agent/agents.py`: `build_planner_agent(model=None)` (7 read tools) and
  `build_override_agent(model=None)` (list_cycles, latest_forecasts, planner_profile,
  record_override; the planner comes from `OverrideDeps`). Model id = `FT_LLM_PROVIDER:FT_LLM_MODEL`
  from Secrets; `defer_model_check=True`, so building needs no key. Tool errors become ModelRetry.
- `agent/replay.py` (format below, recorder, player, JSON diff), `agent/demo.py` (`ft demo
  [--store] [--replay-dir] [--strict]`, registered in cli.py with one import + one line).
- `src/forecasttrail/mcp_server.py`: `forecasttrail-mcp` (mcp 2.x `MCPServer`, the renamed
  FastMCP), the 7 planner tools with read-only annotations, store opened read-only on a GraphWorker.
- `agent/bolt.py`: Bolt writers through `relate serve` (`connect_bolt`, `write_transaction`,
  `run_writes` counting committed / abandoned / retries) and `python -m forecasttrail.agent.bolt
  auth`; the Makefile `serve` target now exports `RELATE_AUTH=<bolt_user>:<FT_BOLT_TOKEN>` when
  the token is set (otherwise serve generates its own token, as before).
- Config: `[agent]` gained `override_delta_min = -0.9`, `override_delta_max = 2.0`,
  `bolt_user = "neo4j"`, `analog_text_launch = "2011-12-31"` (typed in `AgentCfg`).

### Tests (all on the fixture graph, no key, no model download)
- `tests/test_agent_tools.py` (23): every tool against hand-checked fixture values; record_override
  twice -> one Override, one ADJUSTS, one MADE; update keeps one edge; a retryable conflict on the
  first attempt is retried once and commits once; percent-like deltas rejected; read-only store
  refuses the write; default dispatch set cannot reach record_override.
- `tests/test_cypher_guard.py` (60): 21 write forms rejected (incl. case, comments, multiple
  statements, LOAD CSV, FOREACH, CALL subquery writes, IN TRANSACTIONS, schema DDL, procedure
  CALL, USE, EXPLAIN/PROFILE) with the store unchanged; the plan layer alone rejects every write;
  reads with keywords in strings/comments/property keys/quoted labels pass; row cap and timeout
  from settings; read-only connection refuses writes; rollback-only equivalent on :memory:.
- `tests/test_agents.py` (7): tool sets (planner has no write tool), model id from Secrets,
  TestModel and FunctionModel routing through a GraphWorker, rejected Cypher goes back to the
  model, override agent writes for its own planner.
- `tests/test_replay.py` (8): hand-written sessions (`tests/fixtures/replay/*.json`) round-trip and
  play back with no mismatch; changed results and error/result flips are flagged; writes are never
  re-executed; recorder (FunctionModel) -> player round trip; `ft demo` exit codes.
- `tests/test_mcp_server.py` (2): in-process client lists exactly the 7 planner tools, calls
  list_cycles, gets a rejected run_cypher as an error result; stdio subprocess
  (`python -m forecasttrail.mcp_server --store <fixture>`) answers explain_change.
- `tests/test_two_writers.py` (`@cli`, 2 variants): see below.
- `make check` (FT_STORE=stores/tmp/track-c, COLUMNS=200): ruff + pyright clean,
  279 passed, 8 skipped, 2 deselected (the @cli tests).

### Replay format (`runs/replay/*.json`, `forecasttrail.replay/v1`)
`{format, agent: "planner"|"override", model, recorded_at (ISO UTC), context (deps the LLM does
not see, e.g. {"planner": "Sam"}), prompt, tool_calls: [{tool, args, result | error}], answer}`.
`result` is the tool model dumped in JSON mode. Playback re-executes read tool calls live (store
opened read-only), compares with a float tolerance (rel 1e-6), and replays only prompt + answer;
record_override results are shown, never re-executed. `ft demo` warns on mismatches; `--strict`
exits 1. Recorded sessions for the committed store are WP7b (they need a key).

### Two-writer test (`uv run pytest -m cli -k two_writer -s`)
`relate serve` on a seeded tmp store (fixture + 300 synthetic products/planners, labelled
simulated), Bolt on a free port, `RELATE_AUTH` from a fresh random token. Two processes, 300
transactions each, through `agent/bolt.run_writes` (with_retry + RetryStats): a cycle runner
(new 2011-W32 forecast + IN_CYCLE + REVISES; a cold-start forecast with BASED_ON every 10th tx)
and the override agent (agent/record_override on the same products). Invariants: 0 abandoned,
300 committed each, no duplicate Forecast.id, statistical forecasts exactly one IN_CYCLE,
cold-start none, every new forecast one REVISES, Override ids = the ids the writer committed,
each Override one ADJUSTS and one MADE; hot variant: shared counter = 600.
Result (two runs): 2 passed; disjoint: conflicts retried 0; hot counter: conflicts retried 7 and 6,
abandoned 0, counter 600. No `relate serve` left running (fixture terminates it; checked with pgrep).
Finding: a MERGE on an unconstrained key raced into two nodes when both writers created it at the
same time (first hot run: 2 WriterRun nodes). Real writes MERGE on constrained keys (Forecast.id,
Override.id); the test pre-creates its hot node.

### WASM spike (about 10 minutes; node v22.22.0, npm 10.9.4 already on PATH)
Scratch dir `stores/tmp/track-c/wasm`, local install `@relate/relate-wasm@1.5.0` (no global
installs). In Node, `initSync` + `new RelateDb()` works (in-memory CREATE/MATCH return wire JSON).
There is no API to open a `.rl` file or bytes: `RelateDb.open` accepts only `opfs://<name>` and
only inside a browser dedicated worker ("OPFS needs a dedicated worker" in Node; a file path is
refused: "OPFS open requires an opfs://name URI"). So the viewer cannot load
`stores/forecasttrail.rl` directly with 1.5.0. Options for WP8: copy the .rl into OPFS from a
worker and open it (untested; needs a browser), or ship a Cypher script/JSON export and load it
into an in-memory `RelateDb` with `executeScript` (works in Node today). Fixture file:
`stores/tmp/track-c/fixture.rl` (127 KB).

### MCP config snippet (for the owner to test)
Claude Code (from the repo root):
```bash
claude mcp add forecasttrail -- uv run --directory /ABSOLUTE/PATH/TO/forecasttrail \
  python -m forecasttrail.mcp_server --store stores/forecasttrail.rl
```
Claude Desktop (`claude_desktop_config.json`):
```json
{
  "mcpServers": {
    "forecasttrail": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/forecasttrail",
               "python", "-m", "forecasttrail.mcp_server",
               "--store", "stores/forecasttrail.rl"]
    }
  }
}
```
`--store` (or env `FT_MCP_STORE`) may point at any store; default is the committed `.rl`. The
store is opened read-only, so it can run next to a writer. Relate's own MCP is
`relate serve --mcp 7475` (streamable HTTP, basic auth).

### New queries (plan §3 rows to add)
| Query | Params | Returns |
| --- | --- | --- |
| `agent/list_cycles` | none | cycle, as_of, model_version |
| `agent/product` | sku | sku, description, first_sale, launch_price, is_launch |
| `agent/analogs_by_text` | emb, dims, launch, themes, w_theme, k | sku, description, sim, shared_themes, score |
| `agent/cold_start` | sku | cycle, target_week, horizon, value, p10, p90, analogs (list of {sku, description, weight, method, rank}) |
| `agent/latest_forecasts` | planner | cycle, sku, target_week, horizon, value, p10, p90, override_delta_pct |
| `agent/planner` | planner | planner, persona |
| `agent/record_override` (write) | sku, target_week, planner, delta_pct, reason | override_id, forecast_id, cycle, value, adjusted_value |
| `agent/writers_progress` (write, two-writer demo/test) | run | commits |

### Decisions not in the design doc
- ADR-0013 (proposed): GraphWorker thread, layered run_cypher guard, deterministic Override id,
  planner from deps on the override agent.
- record_override adjusts the latest-cycle statistical forecast of (sku, target_week); one
  Override per planner and forecast, repeat = update.
- fva_report regroups fva/by_planner in Python (exact n-weighted), no new FVA query.
- find_analogs by description: day0 only; no price term (an unlisted product has no price);
  themes from the curated keyword list; eligibility date `[agent] analog_text_launch` unless
  `launch` is given. week1 results use `overlap` as `score`.
- run_cypher refuses read-only CALL subqueries (Relate plans them as 'rw') and map keys spelled
  like write keywords (safe side).
- MCP: mcp 2.x renamed FastMCP to MCPServer; the server uses MCPServer. record_override is not
  exposed over MCP.
- `ft demo` warns on live/recorded mismatches and exits 0 unless `--strict` (so a rebuilt store
  does not break the judges' demo); a missing store exits 1.
- Bolt auth user is `[agent] bolt_user` ("neo4j"); the Makefile passes auth via RELATE_AUTH, not
  `--auth`, so the token does not show in `ps`.

### Contract gaps / notes for tracks A and B
- `explain/change` returns `source` only when a logged Change exists in that source for the SKU
  (the OPTIONAL MATCH ties source and change); drivers without a change show `source = null`
  even when they have COMPUTED_FROM lineage (fixture: lag_1 -> sales_history shows null).
- `analog/week1`: `tests/params_base.py` passes `launch_week` / `launch_week_plus_1` as ints
  (70/71), but BOUGHT.first_week is an ISO string in the fixture; the tool passes ISO strings
  ("2011-W29"). Track B should pin the type in §3.
- `analog/week1` returns no `description`; the tool leaves it null.
- `explain/history` matches every Forecast of (sku, target_week), so a cold-start forecast for
  the same week would appear as a "cycle" (its launch week); add `kind: 'statistical'` if that
  is not intended.
- Pre-existing: `tests/test_seam.py::test_cli_build_later_step_needs_store` fails in a narrow
  terminal (rich wraps the message); passes with COLUMNS=200; fails on 3dfe760 as well.

## WP7a review fix round (orchestrator, 2026-12-05)

Fresh review of c12afd5: FAIL, one blocking finding. `agent/bolt.py` wrapped queries in
`neo4j.Query` for `tx.run`, which neo4j 6.4.1 rejects ("Query object is only supported for
session.run"). The wrapper was added in the pyright cleanup after the last `@cli` run, and
`make check` deselects `@cli`. Fix: `tx.run(cast(LiteralString, load_query(name)), params)`.
`uv run pytest -m cli tests/test_two_writers.py`: 2 passed (14.3 s).
Also (reviewer note 2): `run_cypher` clamps explicit `row_cap`/`timeout_s` to the [agent]
settings (a replay file can tighten, never loosen); test added. `make check`: 279 passed,
8 skipped, 2 deselected. Rule for later Bolt changes: rerun the `@cli` test, `make check` does not.
