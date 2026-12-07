# Progress archive (entries up to 2026-12-04, WP0-WP1.1)

Older entries moved from docs/progress.md. The live log is docs/progress.md.

## 2026-12-04 (Fri)

**Done**
- WP0 scaffold verified: `make check` green (18 passed); `ft doctor` ok: Python 3.12.3,
  relate-db 1.5.0, Relate CLI v1.5.0, schema applies (16 statements). Raw xlsx present.
- Subagents created in `.claude/agents/`: data-engineer, forecasting-scientist, graph-engineer,
  agent-engineer, reviewer.
- `docs/plan.md` written (dependency graph, per-WP owners/inputs/outputs/tests, parallel mechanics).

**Decisions not in the design doc**
- Added a SEAM step between WP2 and the parallel tracks (see plan §1).
- E3b/E3c moved from WP5 to WP8 (need agent + key).

**Open risks**
- `docs/design.md` missing: the design doc is a Claude Doc, not readable from Claude Code.
  Acceptance criteria in plan.md are PENDING until it is exported to the repo.
- Repo has no commits yet (branch `master`); worktrees need a base commit.
- 54 `*:Zone.Identifier` files (Windows download metadata) in the tree; must not be committed.

## 2026-12-04 (Fri, later)

**Done**
- `docs/design.md` exported into the repo; CLAUDE.md now links it. Acceptance criteria copied
  verbatim into `docs/plan.md`; plan schedule re-aligned to the design doc's days.
- Housekeeping: Zone.Identifier files deleted and ignored; branch renamed `master` → `main`.

**Plan vs design doc mismatches found (plan fixed to match the doc)**
- WP1 scope includes the scopes (forecast set, launch set, validation/test launches,
  `is_launch`); the plan had omitted them.
- Cleaning rules live in `ingest/clean.py` per the doc (stub had them in `ingest/__init__.py`).
- `make data` must skip when processed files exist.
- WP2 AC includes "< 10 min from scratch", counts matching parquet, and an analog spot check.
- `theme_momentum` (query 5) is listed under WP5 but WP3 needs it as a feature: WP3 implements
  it, WP5 adds its golden.
- WP0 AC "risk table updated with results" is only partly met: two-writer `serve`, WASM, store
  size and explain speed are unchecked (plan §6 assigns them).

**Design doc issues (need the owner's decision, not blocking WP1)**
- The `Forecast` row of the node table is garbled in the export: key column shows
  `sku | cycle | target_week` and the properties column is lost. Needed by the SEAM step.
- Analog queries 3/4 in the doc hard-code `LIMIT 10`/`LIMIT 20`; repo files use `$k`
  (keep `$k`, configured in settings.toml).

## 2026-12-04 (Fri) - WP1 ingest

**Done**
- `ingest/clean.py` (rules 1-6, `weekly_sales`, `customer_product`, `products`), `ingest/scopes.py`
  (forecast set, launch set + validation/test split, `is_launch`), `ingest/raw.py` (download only
  when missing, SHA-256 check, reads both xlsx sheets), `ingest/pipeline.py` (I/O), `ft data
  [--force]` (`make data` skips when outputs exist). Re-exported from `ingest/__init__.py`.
- `make data` run on the real file (~35 s): processed parquet in `data/processed/` (2.9 MB total)
  plus `provenance.json`; provenance table filled in `data/README.md` from that file.
  Re-running with `--force` gives byte-identical parquet.
- `data.raw_sha256` pinned; `data.download_url` and `data.price_bands` added to settings/config.
- Tests: `tests/test_ingest.py` (first pass 24 tests, 28 after review fixes: one per rule 1-6, purity, rule-order counts, schemas,
  price bands, forecast/launch scopes with boundary cases, download without network via a fake
  fetcher, both sheets read, skip-if-present). `make check` green: 42 passed (46 after review fixes, below).
- Review fixes: forecast-set cutoff (see decisions), `iso_week_monday` helper, generated README
  provenance table, duplicate-row count, tests for the cutoff, the ISO helper, the full
  `run_ingest(force=True)` write path on a tiny xlsx, and README == provenance.json.
  `make check` green: 46 passed (28 in `tests/test_ingest.py`).

**Decisions not in the design doc**
- Rule 2 upper-cases StockCode before matching (3,366 raw rows have lower-case suffixes such as
  `72349b`, the same product as `72349B`). Noted in `data/LICENSE` changes.
- Exact duplicate rows (34,335 in raw) are kept: the doc has no dedup rule.
- Rule 4 tie-break: alphabetical first among equally frequent normalized descriptions; rows with
  no description get the SKU's winner.
- Customer IDs are strings without decimals (`"13085"`); a customer's `country` is their most
  frequent country (ties alphabetical).
- Weighted median = lower weighted median (first price whose cumulative qty reaches half).
- `weekly_sales` is a dense grid: every SKU from its first sale week to the last data week, qty 0
  in weeks without sales (196,144 of 419,814 rows have sales). WP2 should load `SOLD` only for
  `qty > 0` unless it decides otherwise. First and last weeks are partial (Tue start, Fri end).
- `week_anchor = "W-MON"` is used as the pandas frequency for the Monday week grid; code rejects
  any non-Monday anchor (rule 6 says ISO weeks).
- `price_band`: cut the SKU's qty-weighted median unit price at the 4 inner quintiles over all
  SKUs (`data.price_bands = 5`); equal prices share a band. Bands hold 905-984 SKUs.
  `products.parquet` also carries `median_price` (useful for analog price similarity).
- Forecast set (fixed after review): only weeks with `week_start` before the Monday of
  `cycles.first` (2011-W30 -> 2011-07-25, derived by `iso_week_monday`, no extra config value)
  count, for both the >= `forecast_min_weeks` selling-week filter (weeks with qty > 0) and the
  top-N revenue ranking (ties by sku). The first version used the full period, which leaked the
  planning window: 134 of its 300 SKUs qualified only through sales in the cycles. Now 326 SKUs
  qualify pre-cutoff; the new set keeps 166 of the old 300.
- Launch set: weeks counted between week starts: launch week >= 16 weeks after the first data
  week (2009-W49), and last data week >= 8 weeks after the launch week. Split by `first_sale`
  date (inclusive windows); launch-set SKUs outside both windows get `split = "none"` (147).
- The 34,335 exact duplicate raw rows are kept and count in `qty`/`n_orders` (now stated in
  `data/README.md`, number from the run).
- The `data/README.md` provenance table is generated by `ft data` between markers
  (`paths.data_readme`); a test checks it equals `provenance.json`, so it cannot drift.
- Dates are stored as midnight timestamps (`first_sale`, `week_start`), not date32.
- Download: UCI static zip (`data.download_url`), stdlib only; `ucimlrepo` not used (not
  exercised against the network). Download date = raw file mtime.

**Numbers for later WPs**
- 4,707 products (doc estimated ~3,500), 5,852 customers, 106 weeks, 480,971 customer-product
  pairs (BOUGHT), 196,144 SKU-weeks with sales (SOLD). Launch set 1,164 (526 validation, 491 test).

## 2026-12-04 (Fri): risk check, two Bolt writers through `relate serve`

**Result: PASS.** Relate keeps every committed write and never duplicates one. Concurrent writes
through `serve` work as the design assumes, with one change to the retry policy (below).

- Serve command (throwaway store, git-ignored):
  `relate serve --database stores/tmp/risk-serve --bolt 17687 --mcp 17475 --auth neo4j:<random hex>`
  Bind: 127.0.0.1 (the default; any other host exposes plaintext, there is no TLS). Ports have no
  defaults. Startup log: `auth: basic (from --auth)`, `Bolt enabled on 127.0.0.1:17687`,
  `MCP (streamable HTTP) listening on http://127.0.0.1:17475 (auth: basic)`.
- Auth: `--auth USER:PASSWORD` (or env `RELATE_AUTH`). Without it, serve generates a token and
  saves it next to the store as `<dir>.auth-token` (0600). The Makefile `serve` target passes no
  `--auth` yet; WP7 must wire `Secrets.ft_bolt_token` to `--auth`/`RELATE_AUTH` (decision for WP7).
- Client: neo4j driver 5.x, `bolt://127.0.0.1:17687`, basic auth, explicit transactions
  (`session.begin_transaction()`), retry only when `Neo4jError.is_retryable()`.
- Workload: 2 processes x 1,000 transactions. Each tx creates a unique `Probe` (uniqueness
  constraint) linked to its `Writer`; the "hot" variant also increments one shared `Counter` node in
  every tx (worst-case contention; a lost update would show as counter != probes).
- Conflict error seen: `Neo.TransientError.Transaction.Outdated` "write-write conflict",
  `is_retryable() == True`. Rollback + retry works.

| Run | Retry policy | Retries (w1/w2) | Gave up | Probes / distinct / counter | Wall | Invariants |
| --- | --- | --- | --- | --- | --- | --- |
| hot counter | 3 attempts, exp. backoff 50 ms | 43 / 45 | 15 / 11 | 1,974 / 1,974 / 1,974 | 7.3 s | FAIL (26 tx dropped by the client) |
| hot counter | 10 attempts, jittered backoff | 21 / 28 | 0 | 2,000 / 2,000 / 2,000 | 7.8 s | PASS |
| disjoint writes (realistic) | 3 attempts | 0 / 0 | 0 | 2,000 / 2,000 / n.a. | 5.6 s | PASS |

All runs: no duplicate ids, every probe has exactly one `WROTE` edge, the per-writer counts match
the commits. In the failed run the counter equals the probe count, so the 26 missing writes are
transactions the client gave up on after 3 attempts. Relate lost nothing that committed.

**Decision for WP7 (proposed):** the design doc's "retry with backoff (max 3)" is too low when both
writers touch the same nodes. Make attempts and backoff config values (`[agent]` in settings.toml,
default 10 attempts, jittered exponential backoff) and use them both in `graph.with_retry` (default
is 3 today) and in the Bolt writers. The two-writer invariant test must count abandoned
transactions and fail if any are dropped silently.
Spike script (throwaway, not in the repo): two-process writer + verifier with the neo4j driver;
Track C turns it into the `@cli` two-writer invariant test.

## 2026-12-04 (Fri): retry policy (graph-engineer)

Implements the approved decision above (config section is `[graph]`, not `[agent]`).

- `config/settings.toml` `[graph]`: `retry_attempts = 10`, `retry_backoff_s = 0.05`,
  `retry_max_wait_s = 5.0`; typed as `GraphCfg` (`ProjectConfig.graph`).
- `graph.with_retry(work, *, attempts=None, backoff_s=None, max_wait_s=None, stats=None,
  rng=None, sleep=time.sleep) -> T`: unset arguments come from `[graph]`; full-jitter backoff
  (sleep before retry n ~ U(0, base * 2**(n-1))), clipped so one call never sleeps more than
  `retry_max_wait_s` in total. Jitter uses a private `random.Random` (or the injected one),
  never the global state.
- Give-up (owner follow-up): when a retryable error outlasts the attempt limit or the backoff
  cap, `with_retry` raises `graph.RetryGaveUpError` (`attempts`, `backoff_s`,
  `reason` = "attempts" | "wait_cap", `last_error`) `from` the last error, so `__cause__` keeps
  the original relate/neo4j error. Messages with the defaults (`random.Random(44)` and `random.Random(1)`): "gave up after 10
  attempts and 2.98 s of backoff (attempt limit 10 reached): write-write conflict" and "gave up
  after 9 attempts and 5.00 s of backoff (backoff cap 5.00 s reached): write-write conflict". Non-retryable
  errors are never wrapped.
- Retries only when `graph.is_retryable(err)`: `relate.Error` with `retryable` true, or a neo4j
  `Neo4jError`/`DriverError` with `is_retryable()` true (neo4j imported lazily). Everything else
  propagates on the first try.
- Observability: optional `graph.RetryStats(retries, gave_up, total_wait_s)` accumulates across
  calls (WP7 prints "conflicts retried: N" from `stats.retries`); logger `forecasttrail.graph`
  logs WARNING per retry and ERROR on give-up.
- Cap choice: 5 s bounds a stalled writer to the same order as `agent.statement_timeout_s`.
  The uncapped worst case of 10 attempts is 0.05 * 511 = 25.6 s (mean 12.8 s); the expected
  sleep of the first 7 retries is 3.2 s, so the cap only binds on a transaction that already
  failed ~7 times, which the spike never produced (49 retries over 2,000 hot-node tx, 0 dropped).
- Cap in practice (1,000 seeds, defaults, always-failing work): 29% give up on the attempt
  limit (10 attempts), 71% on the cap after 8-9 attempts. Owner kept 5 s.
- Tests: `tests/test_retry.py` (38 cases, fake sleep + seeded RNG, no real sleeping): success
  after k retryable failures counts k; non-retryable relate/neo4j/other errors raise at once,
  unwrapped, with 0 retries; give-up after `attempts` raises `RetryGaveUpError` with the exact
  message (attempt count, backoff from the fake sleep), `__cause__ is` the last error, records
  `gave_up`, logs WARNING/WARNING/ERROR with the same message; wait-cap give-up: exact message,
  reason "wait_cap", cause chained; neo4j `TransientError` give-up keeps the cause; total
  wait <= cap over 20 seeds; jitter within the exponential window and
  deterministic per seed; global `random` state untouched; stats accumulate across calls; neo4j
  `TransientError`/`ServiceUnavailable` retried, `ClientError` not; defaults read from config
  (monkeypatched `get_config`), explicit arguments override. Real two-writer concurrency stays
  out of the default suite (WP7 `@cli` test).

## 2026-12-04 (Fri): WP1 review

- Review 1: FAIL. Forecast set was selected with data after the first cycle (134/300 SKUs
  qualified only through forecast-window sales). Fixed: cutoff = Monday of `cycles.first`.
- Review 2 (fresh reviewer): PASS. `make check` 46 passed. Independent recomputation of the
  forecast set from `weekly_sales.parquet` matches the committed file.
- design.md Scopes table updated with the pre-cycle cutoff.

**Open items carried forward**
- No test covers the pipeline wiring of the cutoff (`pipeline.py` passing `cutoff` to
  `forecast_set`); the committed data is verified correct. Add a `build_tables` test crossing
  `cycles.first` in WP3 (owner: forecasting-scientist, who consumes the forecast set).
- `raw.py` download timeout (120 s) is hard-coded; move to `[data]` when next touched.
- `customer_product` (`first_week`, `qty`, `n_orders`) and the rule-4 description vote use the
  whole period. See plan WP2/WP6 notes on BOUGHT leakage.

## 2026-12-04 (Fri): WP1.1 ingest amendments (data-engineer)

**Done** (not committed; design.md rule 7 text left to the orchestrator)
- Rule 7 `drop_exact_duplicates` (clean.py): drops rows equal on all 8 source columns, keeps the
  first; runs first, on the raw rows. ADR-0004. Supersedes the WP1 decision to keep duplicates;
  the "Exact duplicate raw rows" README row is replaced by "After rule 7" (34,335 dropped).
- Leakage rule L-c: `launch_window` + `products`: `launch_price` (renamed from `median_price`) =
  qty-weighted median unit price over the SKU's first `data.price_band_weeks = 2` ISO weeks with
  sales (not calendar weeks: a gap week does not count); `price_band` = quintile band of
  `launch_price`, edges over all SKUs' launch prices.
- `products.curve_complete` = `first_sale` + 7 * `analog.curve_weeks` days (L-b input).
- Provenance: new keys `price_band_weeks`, `price_band_counts`; `raw_exact_duplicate_rows` removed
  (= raw - after rule 7). `ft data` summary table and data/README.md regenerated.
- Row counts: raw 1,067,371 -> rule 7 1,033,036 -> rule 1 1,013,932 -> rule 2 1,009,142 ->
  rule 3-5 1,003,214. Products/customers/weeks, `customer_product` pairs, SOLD rows unchanged.
- Changes vs WP1 parquet: forecast set 299/300 overlap (`21329` out, `21507` in, both at rank
  299-300; ranks move <= 9); launch set identical (1,164: 526/491/147, depends only on
  `first_sale`); `price_band` changed for 1,853 of 4,707 SKUs (383 of 1,164 launches); bands now
  986/994/1,103/709/915 (were 942/984/905/956/920; unequal because many launch prices tie at
  the quintile edges 0.85/1.65/2.95/4.95 and ties go to the lower band).

**Tests** (`tests/test_ingest.py`, 32 cases; `make check` 86 passed)
- `test_rule7_drops_exact_duplicate_rows_only` (fails when the rule is a no-op: checked by
  mutation, along with the rule-order count test and `build_tables` test).
- `test_launch_window_is_first_selling_weeks_not_calendar_weeks`,
  `test_price_band_ignores_prices_after_launch_window` (third-week prices x1000 leave products
  identical; with a 3-week window the bands flip, so the test has teeth),
  `test_curve_complete_is_first_sale_plus_curve_weeks`.

**Decisions not in the design doc**
- Rule 7 runs before rule 1 on source values (before trimming/upper-casing): later counts are
  net of duplicates; rows equal only after normalization are kept.
- `n_orders` was never inflated by duplicates (distinct invoices; duplicates share the invoice);
  `qty` was +1.9% overall, per SKU median 0.7%, p90 4.3%, p99 14% (not uniform). ADR-0004.
- "First N weeks with sales" = first N distinct ISO weeks with a clean row, not N calendar weeks
  from `first_sale`.
- `median_price` renamed `launch_price` (no other code used it). `curve_complete` is a midnight
  timestamp like `first_sale`.

## 2026-12-04 (Fri): analog price scoring and schema (orchestrator, owner decision)

- ADR-0005: day-0 analog score uses `|log(p.launch_price / n.launch_price)|` instead of
  price-band distance; `price_band` is display-only. `queries/schema/schema.cypher` vector
  index now `WITH [p.first_sale, p.launch_price, p.curve_complete]`; `queries/analog/day0.cypher`
  filters `p.curve_complete <= $launch` inside `SEARCH` (rule L-b) and uses the log distance.
- Verified on relate-db 1.5.0 before editing: inclusive date range on `curve_complete` inside
  `SEARCH` works; `log()` is the natural log. Pinned by two new tests in
  `tests/test_relate_capabilities.py`; the `<>` rejection test now uses `launch_price`.
- design.md updated (query 3, Product row, indexes, rule 7, retry wording); ADR-0004 states the
  per-SKU skew (median 0.7%, 1% of SKUs at 14% or more) as the justification.
- `analog/week1.cypher` still uses `first_sale < $launch` and unfiltered `p_customers`: WP6 fixes
  it under rules L-a/L-b (out of scope today).
- `make check`: 90 passed.

## Track C log: WP7a agent groundwork (merged 2026-12-05)

Moved verbatim from `docs/progress-track-c.md` at merge time.

### Milestones (running log)

- 2026-12-05: tools, run_cypher guard, record_override, PydanticAI wiring, replay + `ft demo`,
  MCP server and the two-writer `@cli` test are written; their tests pass. Left: pyright
  cleanup, WASM spike, `make check`, final write-up.
- 2026-12-05: pyright/ruff clean. `make check` (FT_STORE=stores/tmp/track-c, COLUMNS=200):
  279 passed, 8 skipped. Without a wide terminal one pre-existing SEAM test fails
  (test_seam::test_cli_build_later_step_needs_store: rich wraps a long tmp path; fails on
  3dfe760 too). Next: WASM spike.
- 2026-12-05: WASM spike done (result below). Next: final write-up.

### WP7a summary (2026-12-05)

#### Done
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

#### Tests (all on the fixture graph, no key, no model download)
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

#### Replay format (`runs/replay/*.json`, `forecasttrail.replay/v1`)
`{format, agent: "planner"|"override", model, recorded_at (ISO UTC), context (deps the LLM does
not see, e.g. {"planner": "Sam"}), prompt, tool_calls: [{tool, args, result | error}], answer}`.
`result` is the tool model dumped in JSON mode. Playback re-executes read tool calls live (store
opened read-only), compares with a float tolerance (rel 1e-6), and replays only prompt + answer;
record_override results are shown, never re-executed. `ft demo` warns on mismatches; `--strict`
exits 1. Recorded sessions for the committed store are WP7b (they need a key).

#### Two-writer test (`uv run pytest -m cli -k two_writer -s`)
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

#### WASM spike (about 10 minutes; node v22.22.0, npm 10.9.4 already on PATH)
Scratch dir `stores/tmp/track-c/wasm`, local install `@relate/relate-wasm@1.5.0` (no global
installs). In Node, `initSync` + `new RelateDb()` works (in-memory CREATE/MATCH return wire JSON).
There is no API to open a `.rl` file or bytes: `RelateDb.open` accepts only `opfs://<name>` and
only inside a browser dedicated worker ("OPFS needs a dedicated worker" in Node; a file path is
refused: "OPFS open requires an opfs://name URI"). So the viewer cannot load
`stores/forecasttrail.rl` directly with 1.5.0. Options for WP8: copy the .rl into OPFS from a
worker and open it (untested; needs a browser), or ship a Cypher script/JSON export and load it
into an in-memory `RelateDb` with `executeScript` (works in Node today). Fixture file:
`stores/tmp/track-c/fixture.rl` (127 KB).

#### MCP config snippet (for the owner to test)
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

#### New queries (plan §3 rows to add)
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

#### Decisions not in the design doc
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

#### Contract gaps / notes for tracks A and B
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

### WP7a review fix round (orchestrator, 2026-12-05)

Fresh review of c12afd5: FAIL, one blocking finding. `agent/bolt.py` wrapped queries in
`neo4j.Query` for `tx.run`, which neo4j 6.4.1 rejects ("Query object is only supported for
session.run"). The wrapper was added in the pyright cleanup after the last `@cli` run, and
`make check` deselects `@cli`. Fix: `tx.run(cast(LiteralString, load_query(name)), params)`.
`uv run pytest -m cli tests/test_two_writers.py`: 2 passed (14.3 s).
Also (reviewer note 2): `run_cypher` clamps explicit `row_cap`/`timeout_s` to the [agent]
settings (a replay file can tighten, never loosen); test added. `make check`: 279 passed,
8 skipped, 2 deselected. Rule for later Bolt changes: rerun the `@cli` test, `make check` does not.

## Track B log: WP6 analogs and E4 (merged 2026-12-07)

Moved verbatim from `docs/progress-track-b.md` at merge time.

Branch `track-b` (from 3dfe760), store `stores/tmp/track-b`. Log, newest milestone last.

### Milestone 1 (2026-12-05): method, queries, tests; lint + types green

- Queries: `analog/day0` (+ `price_dist` column, tie-break `sku`), `analog/week1` (rewritten for
  L-a/L-b, ISO-string `$launch_week`, `description`, `cosine`), new `analog/curves`,
  `analog/products`, `analog/eligible`, `analog/cold_start_counts`, `load/cold_start_forecasts`,
  `load/based_on`.
- Code: `analog/method.py` (pools, ranking, curves, tuning, evaluation, bootstrap, graph rows),
  `analog/step.py` (`@build_step("analogs")`), `experiments/e4.py` (`@experiment("e4")`).
- Tests: `tests/test_analog.py` 16 passed (L-a, L-b, tuning isolation, curves, contract writes).
- First full run (before week-1 shrink): week-1 rescaling with the exact rule blew up on launches
  whose mean analog shape has little week-1 mass (WAPE 1.71, CI 0.81–3.62). Added a tuned
  log1p shrink between the day-0 level and the week-1 rescaled level (shrink = 1 is the design
  doc's exact rule; it is in the grid).

### Milestone 2 (2026-12-05): `ft eval e4` on stores/tmp/track-b

`FT_STORE=stores/tmp/track-b uv run ft eval e4`: wall 407 s (tune 161 s on 526 validation
launches, test evaluation 260 s on 491 launches), max RSS 0.8 GB. Writes `eval/results/e4.csv`
(6 rows) and `eval/results/e4_tuning.csv` (204 grid rows). Runtime guard: the tuning reader saw
no test launch (as `$new`, in `$skus`, or in any returned row).

Coordinator additions handled: `analog/week1` compares ISO-string weeks (`$launch_week` =
'2011-W02'), `find_analogs` refuses a non-string week (`test_week1_launch_week_is_an_iso_string`),
returns `description`; `tests/params_base.py` passes `launch_week: "2011-W09"` (fixed on main).
Load queries live in `queries/load/analog/` (at the time `tests/test_load.py` counted
`queries/load/*.cypher` as base-build queries).

### Milestone 3 (2026-12-05): week ids, score scale, PROFILE

- **Week ids** (`tests/test_week_ids.py`, 29 passed): ingest labels (`clean.week_start` +
  `clean.iso_week_label`) are `^\d{4}-W\d{2}$` with the ISO week-year (2010-01-01 → 2009-W53,
  2012-01-01 → 2011-W52); sorting ids as strings = sorting dates across 2009/10, 2010/11,
  2011/12 (equal ids within a week); round trip through `clean.iso_week_monday`; `analog.method.
  iso_week_id` agrees; the processed parquet (`week_iso`, `first_week`) matches. Ingest is correct.
- **Score scale**: Relate's cosine SEARCH score is (1 + cos) / 2. Curve weights now use
  `cosine_weight = clip(2 * score - 1, 0)` (day 0: score incl. theme/price terms; vector kNN:
  sim; week-1 mix: day-0 part on this scale). Ranking keeps `sim` (tuned weights absorb the
  factor 2; ADR-0005 "Score scale"). Test `test_orthogonal_analog_weighs_zero_identical_weighs_one`
  (fixture `ortho_graph`, 2-d vectors). Documented in day0.cypher, week1.cypher, ADR-0005, README.
  E4 and the build were re-run after this change (numbers below are the post-change ones).
- **PROFILE** on stores/tmp/track-b, all 491 test launches (script in the scratchpad, summing
  `actual.db_hits` over the plan tree of `PROFILE` + query):

| Query | $k | db hits median / p95 / max | ms median / p95 / max | total s |
| --- | --- | --- | --- | --- |
| analog/day0 | 50 | 247 / 331 / 419 | 3.1 / 4.2 / 15.5 | 1.6 |
| analog/week1 | 200 | 487,829 / 491,967 / 498,469 | 547 / 1,285 / 1,774 | 283 |
| analog/week1 | 10 | 487,829 / 491,967 / 498,469 | 543 / 1,386 / 2,006 | 295 |

  day0: index seek on sku, vector SEARCH (50 rows, ~3 ms), theme expand 227 hits. week1: ~99 %
  of hits are the `p_customers` expand (`(p)<-[b3:BOUGHT]-()` with `first_week < $launch_week`,
  e.g. 487k hits / 345k rows for 2,457 candidates of 23406); `$k` does not matter (the count is
  needed before ranking). No index helps: the L-a filter is on a relationship property and the
  count must be as of the launch week, so it cannot be precomputed on Product. 0.5 s median is
  acceptable for agent use; E4 runs it once per launch.

### Milestone 4 (2026-12-05): WP6 done — build, E4, contracts, decisions

**Runs** (stores/tmp/track-b, after the score-scale change):
- `ft build --step analogs`: wall 469 s (tune 175 s on 526 validation launches, forecast 307 s
  on 491 test launches), max RSS 0.8 GB, 0 retries. Wrote **3,928 cold-start Forecasts** (491 test
  launches × 8 horizons, day 0) and **19,640 BASED_ON** (top 5 per Forecast); store check:
  IN_CYCLE 0, every Forecast has one FOR and one TARGETS. Directory store 39 → 40 MB.
- `ft eval e4`: wall 461 s (tune 186 s, test evaluation 292 s), max RSS 0.8 GB.

**Tuned on validation (526 launches, 2010) only**: w_theme 0.0, w_price 0.05, k 20; week 1:
mix 0.25, k_week1 20, shrink 0.5; vector-only kNN k 20 (grid in `eval/results/e4_tuning.csv`).
The theme bonus does not help on validation (w_theme 0 wins); customer evidence helps a little
(mix 0.25 vs 0: validation WAPE 0.905 vs 0.907 before the score-scale change).

**E4 (test launches, 2011, n = 491; 95 % percentile bootstrap over launches, 2,000 resamples,
seed 2026; Δ = baseline − analog, paired, positive = analog better)** from `eval/results/e4.csv`:

| Mode | Method | Weeks | WAPE (curve) | 8-week total error | WAPE wk 2–8 | Δ WAPE | Δ total error | p10–p90 coverage |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| day0 | analog | 1-8 | 0.988 [0.935, 1.043] | 0.822 [0.734, 0.895] | 0.894 [0.844, 0.946] | — | — | 0.938 |
| day0 | theme_avg | 1-8 | 0.974 [0.941, 1.005] | 0.829 [0.761, 0.889] | 0.898 [0.872, 0.926] | -0.014 [-0.065, +0.028] | +0.007 [-0.046, +0.057] |  |
| day0 | vector_knn | 1-8 | 1.058 [0.997, 1.148] | 0.899 [0.814, 0.974] | 0.954 [0.900, 1.020] | +0.070 [+0.017, +0.147] | +0.077 [+0.021, +0.155] |  |
| week1 | analog | 2-8 | 0.803 [0.754, 0.879] | 0.645 [0.564, 0.714] | 0.803 [0.754, 0.879] | — | — | 0.962 |
| week1 | theme_avg | 2-8 | 0.833 [0.794, 0.896] | 0.724 [0.666, 0.775] | 0.833 [0.794, 0.896] | +0.029 [+0.010, +0.049] | +0.079 [+0.055, +0.112] |  |
| week1 | vector_knn | 2-8 | 0.797 [0.771, 0.827] | 0.686 [0.594, 0.773] | 0.797 [0.771, 0.827] | -0.006 [-0.055, +0.023] | +0.042 [+0.017, +0.061] |  |

Reading: at day 0 the hybrid analog beats vector-only kNN (CI excludes 0) and ties the
theme-average curve. After week 1 it beats the theme average on both metrics and vector-only kNN
on the 8-week total (curve WAPE tied). Week-1 information cuts weeks 2–8 WAPE from 0.894 to 0.803.
WAPE near 1 at day 0 means cold-start levels are hard (intermittent, skewed launches). p10/p90
over-cover (0.94–0.96 vs nominal 0.80): the validation multipliers are wide.

**Tests** (after the rebase onto f74bdcb and the review fixes; `FT_STORE=stores/tmp/track-b
make check`: ruff, pyright 0 errors, pytest **345 passed, 2 deselected**; `tests/test_analog.py`
23 tests, `tests/test_week_ids.py` 29):
- L-a: `test_la_late_customers_change_neither_shared_nor_p_customers`.
- L-b: `test_lb_day0_excludes_candidate_completing_one_day_after_launch`,
  `test_lb_week1_excludes_candidate_completing_one_day_after_launch`,
  `test_pool_shapes_sum_to_one_and_candidates_precede_launch`.
- Tuning isolation: `test_tuning_reads_only_validation_launches` (asserts on every `$new`,
  `$skus` and returned SKU), `test_tune_refuses_test_launches`; plus the runtime guard in e4.
- Week 1 reads only week 1: `test_forecasts_ignore_new_product_weeks_after_week1`.
- Score scale: `test_orthogonal_analog_weighs_zero_identical_weighs_one`.
- Others: curve shape/level/shrink, Python re-rank = Cypher ranking, E4 table determinism,
  Forecast contract + idempotent writes, ISO-string `$launch_week`, goldens
  (`queries/golden/analog_22957.json`), `tests/test_week_ids.py`.

**Queries for plan §3** (new or changed):

| Query | Params | Returns |
| --- | --- | --- |
| `analog/day0` (changed) | new, launch (DATE), w_theme, w_price, k | sku, description, sim, shared_themes, price_dist, score |
| `analog/week1` (changed) | new, launch (DATE), launch_week (ISO string), k | sku, description, shared_customers, p_customers, overlap, cosine |
| `analog/curves` | skus | sku, first_sale, week_iso, week_start, qty |
| `analog/products` | skus | sku, first_sale, curve_complete, launch_price, themes |
| `analog/eligible` | launch (DATE) | sku, first_sale, curve_complete, launch_price, themes |
| `analog/cold_start_counts` | none | forecasts, based_on, in_cycle, bad_identity |
| `load/analog/cold_start_forecasts` | rows: id, sku, cycle, target_week, horizon, value, p10, p90 | — |
| `load/analog/based_on` | rows: id, analog, weight, method, rank | — |

`analog/week1` no longer reads `$launch_week_plus_1` (it would let week-2 buyers in; ADR-0010 §1);
callers that still pass it are fine (Relate ignores unused parameters, checked).
Cold-start Forecasts: `id = sku:launch_week:target_week`, `cycle` = launch week, `horizon` 1–8
(1 = launch week), `kind` 'cold_start', `value`/`p10`/`p90` in units, FOR + TARGETS, no IN_CYCLE,
BASED_ON {weight, method 'day0', rank 1–5}.

**Decisions not in the design doc**: ADR-0010 (week-1 definition, customer cosine, mix, week-1
level shrink, raw-cosine weights, p10/p90 method, day-0-only test-launch graph writes with top-5
BASED_ON, censored analogs kept, `queries/load/analog/`); ADR-0005 "Score scale" section; config
keys appended in `[analog]` (pools, grids, bootstrap, graph_split, graph_based_on_top).
Stub change: `analog.cold_start_curve(shapes, levels, weights, week1_obs, shrink)` and
`find_analogs(reader, launch, mode, k, ...)` replace the WP0 signatures (no other callers).


### Review fix round (2026-12-05, on 9e94c86)

- B1: goldens for every new query on the built store, written and checked by shared code
  (`tests/goldens_track_b.py`, `python -m tests.goldens_track_b`; trailing newline):
  `analog_22957.json` (day0, week1; unchanged), `analog_curves_22957.json` (analog/curves and
  analog/products for 22957, 35914, 22148), `analog_eligible_22957.json` (4,025 rows + sha256 of
  the sorted skus), `analog_cold_start_counts.json` (3,928 / 19,640 / 0 / 0; skipped when the
  analogs step has not run). Tests: `test_built_store_analog_goldens[...]`,
  `test_built_store_cold_start_counts_golden`, `test_golden_files_end_with_a_newline`.
- N1: ADR-0010 §6 notes that validation outcomes reach late Feb 2011 (calendar split).
- N3: a `$pool` parameter works inside SEARCH, but a missing parameter is an error
  (`ParameterMissing`), so adding it would break every analog/day0 caller (agent tools,
  tests/test_load.py). Kept the literal `LIMIT 50`, added `config.DAY0_SEARCH_LIMIT` and a validator
  (`k, grid_k <= day0_pool <= 50`), commented the coupling in day0.cypher; test
  `test_day0_search_limit_matches_config`.
- N4: e4.csv now has a `shrink` column (re-ran `ft eval e4`, 439 s wall): every other column and
  e4_tuning.csv are byte-for-byte identical to the previous run; no E4 number changed.
- N5: params_track_b.py comment fixed. N7: counts above updated.

### Milestone 5 (2026-12-05/07): owner decisions — week-1 equality, purge gap

- `analog/week1`: the new product's customers are `b.first_week = $launch_week` (equality; no
  `$launch_week_plus_1` anywhere in Track B code; agent/tools.py still passes it, harmless, WP7b).
  The week-2 buyer (c4) stays excluded in `test_la_late_customers_change_neither_shared_nor_p_customers`.
- **Purge gap**: `scope.validation_launch_to` 2010-12-31 → 2010-11-04. Test
  `test_purge_gap_validation_curves_end_before_test_launches` (config-driven: validation_launch_to
  + curve_weeks < test_launch_from, and the same for max validation launch in launch_set).
- **What the split change touched** (this worktree only, `ft data --force`, 36 s): only
  `data/processed/launch_set.parquet` (`split` column: 67 launches validation → none),
  `data/processed/provenance.json` (counts, run_at) and `data/README.md` (generated table). The
  other parquets are identical (frame-equal; git sees them unchanged), `is_launch` membership is
  unchanged, so the base graph, Product properties and `queries/golden/base_counts.json` do not
  change; the store needed no rebuild. Launch split now 1,164 = 459 validation / 491 test /
  214 none (was 526 / 491 / 147).
- Re-ran `ft build --step analogs` (353 s wall; 3,928 Forecasts, 19,640 BASED_ON, checks pass)
  and `ft eval e4` (373 s wall). e4 also writes `eval/results/e4_intervals.csv` (p10/p90
  multipliers per mode and horizon).
- Tuned params, before (526 validation launches) → after (459): w_theme 0.0 → 0.0, w_price 0.05
  → 0.05, k 20 → 20, mix 0.25 → **0.0**, k_week1 20 → **10**, shrink 0.5 → **0.25**, kNN k 20 → 20.
  p90 multipliers day 0 [1.84, 6.93, 4.89, 25.1, 64.2, 8.86, 7.07, 7.86] → [1.94, 7.07, 4.91,
  28.1, 75.5, 9.70, 8.01, 9.48]; week 1 [1.32, 10.6, 7.80, 40.3, 94.0, 14.8, 10.2, 14.2] →
  [1.86, 9.25, 7.58, 65.4, 74.2, 15.8, 13.0, 14.8]; p10 multipliers are 0 from week 2 on
  (intermittent sales) both times, week 1: day0 0.025 → 0.026, week1 0.148 → 0.062.
  With the purge gap the customer graph is no longer chosen for week 1 (mix 0).
- E4 after the purge gap (test n = 491; Δ = baseline − analog):

| Mode | Method | WAPE | 8-week total error | Δ WAPE | Δ total error | p10–p90 cov. |
| --- | --- | --- | --- | --- | --- | --- |
| day0 | analog | 0.988 [0.935, 1.043] | 0.822 [0.734, 0.895] | — | — | 0.942 |
| day0 | theme_avg | 0.974 [0.941, 1.005] | 0.829 [0.761, 0.889] | -0.014 [-0.065, +0.028] | +0.007 [-0.046, +0.057] |  |
| day0 | vector_knn | 1.058 [0.997, 1.148] | 0.899 [0.814, 0.974] | +0.070 [+0.017, +0.147] | +0.077 [+0.021, +0.155] |  |
| week1 | analog | 0.803 [0.775, 0.836] | 0.677 [0.571, 0.772] | — | — | 0.952 |
| week1 | theme_avg | 0.828 [0.811, 0.848] | 0.754 [0.677, 0.827] | +0.025 [-0.004, +0.052] | +0.077 [+0.040, +0.125] |  |
| week1 | vector_knn | 0.810 [0.786, 0.836] | 0.720 [0.626, 0.810] | +0.007 [-0.015, +0.028] | +0.043 [+0.017, +0.073] |  |

  Day-0 rows are unchanged (same day-0 params; coverage 0.938 → 0.942). Week 1 changed: analog
  total error 0.645 → 0.677; vs theme average the WAPE gain is no longer significant (CI now
  includes 0), the total-error gain stays; vs vector kNN the total-error gain stays.
- `FT_STORE=stores/tmp/track-b make check`: ruff, pyright clean, pytest **346 passed, 2 deselected**.

## Track A log: WP3 cycles/model/SHAP and WP4 simulation (merged 2026-12-07)

Moved verbatim from `docs/progress-track-a.md` at merge time.

### 2026-12-04 WP3: planning cycles, LightGBM tweedie, conformal p10/p90, SHAP top-5 + OTHER

**Done**
- `forecast/` implemented: `calendar.py` (cycle ids, as_of, ISO-week arithmetic), `features.py`
  (pure feature panel as known at as_of), `model.py` (LightGBM tweedie, split-conformal
  p10/p90, TreeSHAP via `pred_contrib`, top-k + OTHER), `cycles.py` (input assembly with
  `sim.apply_changes`, graph feature, `run_cycle`, writes, read-back checks), `step.py`
  (`@build_step("cycles")`).
- `sim.apply_changes`: pass-through for an empty changes frame only (`sim.no_changes()` builds
  one with the `plan_changes` columns); non-empty raises `NotImplementedError("WP4")`.
- `features/theme_momentum.cypher` fixed: restricted to `$skus`, each sibling counted once
  (`WITH DISTINCT p, q`; the draft double-counted siblings sharing several themes), divisor
  `$weeks` instead of the hard-coded 4.0.
- Config: `[model]` gained version, season_length, christmas_weeks, theme_momentum_weeks,
  LightGBM hyper-parameters, num_threads, quantiles, conformal_weeks (typed in `ModelCfg`).
- ADR-0007: one model per cycle with horizon as a feature (base value stays on `Cycle`),
  split-conformal quantiles, target-week convention, OTHER lineage.

**Real build** (`ft build --step cycles` on `stores/tmp/track-a`, FT_STORE/FT_RAW_DIR set)
- Wall time 96 s (step 91.4 s). Cycle 2011-W30: 53 s (51.7 s of it is the theme_momentum
  query at ~85 origins x 0.57 s, cached for later cycles); later cycles 2.2-9.2 s each
  (~0.8 s features, ~1.2 s two LightGBM fits + SHAP, 0.4-7.5 s writes). Retries: 0.
- Counts: Cycle 12, Forecast 14,400 (300 SKUs x 4 horizons x 12), DRIVEN_BY 86,400 (6 per
  forecast), REVISES 9,900 (900 per cycle from W31), IN_CYCLE / FOR / TARGETS 14,400 each,
  Driver 13, Source 5, COMPUTED_FROM 13.
- Additivity read back from the graph, every forecast: max |Cycle.base_value + sum(shap) -
  log(value)| = 2.93e-14. Base values 4.072-4.092 (log scale).
- Accuracy over all 12 cycles vs SOLD actuals (missing = 0), h = 1/2/3/4: WAPE 0.638 / 0.668 /
  0.652 / 0.634, bias -0.007 / 0.018 / 0.022 / -0.004, [p10, p90] coverage 0.806 / 0.800 /
  0.803 / 0.796 (nominal 0.80). Rank-1 driver counts: rolling_12 9,561, week_of_year 3,150,
  lag_52 838, price 464, sku_age 213, rolling_4 169, theme_momentum 3, lag_1 2. (Scratch
  measurement, not an eval output; E1/E2 in WP5 produce the reported numbers.)

**Tests** (`tests/test_forecast.py`, 11 tests, ~8 s; model tests on the WP2 real-data slice)
- Leakage: `test_leakage_perturbing_data_after_as_of_changes_nothing` (sales, prices and graph
  SOLD after as_of perturbed -> identical features, graph feature, forecasts, quantiles, SHAP;
  plus a non-vacuity check that a later cycle does see the perturbation),
  `test_features_respect_as_of`.
- Additivity: `test_written_cycles_additivity_and_contract` (every written forecast within 1e-6,
  6 DRIVEN_BY, one IN_CYCLE, OTHER rank 6 with null feature_value, REVISES counts,
  p10 <= value <= p90, Cycle.as_of DATE), `test_built_store_cycles_additivity` (real store),
  `test_top_drivers_rank_and_other_sum`.
- Determinism: `test_determinism_same_seed_same_forecasts`, `test_rerun_is_idempotent` (same
  graph, no duplicate edges after a second run).
- L-d: `test_ld_build_tables_forecast_set_uses_pre_cycle_cutoff` (synthetic raw frame crossing
  cycles.first through `build_tables`).
- Also: `test_twelve_cycles_from_settings`, `test_driver_lineage`,
  `test_apply_changes_passes_empty_frame_through`.
- `make check`: ruff, format, pyright clean; 206 passed.

**Decisions not in the design doc**
- Horizon strategy, quantiles, target week, OTHER lineage: ADR-0007. Origin = last complete
  week L = cycle week - 1; lead from L = h + 1, for training and prediction alike.
- `lag_k` is relative to the origin (lag_1 = last complete week), except `lag_52`
  (= `season_length`), which is aligned to the target week (same week last year).
- `price` = last known weekly price at the origin (forward-filled); no future price plan.
- `sku_age` = weeks from the first selling week in the data known at as_of to the target week.
- `theme_momentum` at origin L = mean weekly units of theme siblings over weeks L-3..L
  (`$as_of` = Sunday ending L). Null when the query returns no row (22 of 300 SKUs at 2011-W30: no theme sibling). It reads SOLD
  from the graph, so WP4 data revisions applied to the sales frame do not reach it.
- Christmas-season flag = target ISO week 38-50 (the weeks where forecast-set volume is
  elevated).
- Drivers (13): lag_1, lag_2, lag_4, lag_52, rolling_4, rolling_12, week_of_year,
  christmas_season, price, sku_age, theme_momentum, horizon, OTHER. Lineage: lags, rolling,
  sku_age -> sales_history; calendar features -> calendar; price -> price_list; theme_momentum ->
  product_graph + sales_history; horizon -> model; OTHER -> none.
- Re-runs delete a forecast's DRIVEN_BY edges before rewriting them (same transaction), so a
  different top 5 leaves no stale edges.
- Shared test edit: `tests/test_load.py` assumed the store and `queries/load/` hold only the base
  graph. Count checks now compare only base labels/types; the retry test counts the 8 base load
  queries. Tracks B/C will hit the same assumption when they add loaders or nodes.

**New queries (for plan §3)**

| Query | Params | Returns |
| --- | --- | --- |
| `features/theme_momentum` | skus, from, as_of, weeks | sku, theme_momentum |
| `forecast/additivity` | none | id, cycle, value, base_value, shap_sum, n_drivers |
| `forecast/in_cycle_counts` | none | id, n_in_cycle |
| `forecast/cycle_summary` | none | cycle, as_of, model_version, base_value, forecasts, revises |
| `forecast/clear_driven_by` | ids | (write) |
| `load/{sources,drivers,cycles,forecasts,driven_by,revises}` | rows | (write) |

`queries/README.md` not edited (new folder `forecast/`: WP3 read-back checks). No golden
outputs yet for the new read queries (they need the committed store, WP8).

### WP4 (in progress, 2026-12-05)

- Milestone 1: config `[simulation]` extended (typed in `SimulationCfg`); `sim/__init__.py`
  implemented (plan_changes, apply_changes, model_for_cycle, personas); `sim/step.py`
  (`@build_step("simulation")`); cycles step applies the plan; queries `load/{changes,
  change_affects,planners,overrides}` and `sim/*`. christmas_weeks re-derived from 2010 only:
  [39, 48] (`forecast.features.elevated_season`, see ADR-0008). Tests and rebuild pending.
- Milestone 2: `tests/test_sim.py` (14 tests) green on the fixture slice; `forecast/step.py`
  refactored into `run_cycles` (shared by the step and tests). Real `ft build --step cycles`
  running.
- Milestone 3: real rebuild done. `ft build --step cycles` (plan applied) 1654 s: rewrite writes
  were ~140 s/cycle because DELETE + MERGE of the same DRIVEN_BY edges in one transaction is
  pathological in relate-db 1.5.0 (115.7 s vs 0.23 s as two transactions, measured on a store
  copy). Fixed: `forecast/clear_stale_driven_by` (deletes only edges to drivers that left the
  top-k) in its own transaction, then `load/driven_by` (replaces `forecast/clear_driven_by`).
  `ft build --step simulation` 6.9 s; rerun byte-identical (graph snapshot + both CSVs).

### WP4: Simulation (done 2026-12-05, not committed)

**Built** (`stores/tmp/track-a`, FT_STORE/FT_RAW_DIR set)
- `ft build --step cycles` with the plan applied: 108 s (first-cycle features 60 s for
  theme_momentum; writes 0.4 s/cycle after the DRIVEN_BY fix; the first rebuild before the fix
  took 1654 s). Forecasts and edge counts identical on a second run; additivity 2.31e-14;
  model_version lgbm-tweedie-v1 for W30-W34, v2 from W35 (model_bump_cycle 6) on.
- `ft build --step simulation`: 6.9 s; rerun byte-identical (graph snapshot, both CSVs).
- Counts: Change 49 (data_revision 24, price_change 24, model_bump 1; 48 distinct SKUs),
  IN_SOURCE 49, AFFECTS 348 (48 + 300 for the model_bump); Planner 3; Override 144
  (christmas_booster 48, stockout_fixer 48, random_tweaker 48), MADE 144, ADJUSTS 144.
- `data/ground_truth/changes.csv` (49 rows) and `overrides.csv` (144 rows).

**Tests** `tests/test_sim.py` (14): plan determinism + counts per cycle + labels; revision
eligibility; plan prefix independence of later cycles; apply_changes only touches its cycle and
later (revision persists, price persists, inputs not mutated); empty pass-through; model bump
from its cycle on (feature set fixed); persona determinism + rules + id format; planners
labeled; stockout/christmas-line helpers; elevated_season; christmas_weeks derived from 2010
only (real data); end-to-end on the fixture store (bump persists, cycles rerun adds no edges,
simulation rerun identical graph + CSVs, graph == CSV == plan, sources, AFFECTS); leakage with
changes applied (plus non-vacuity: only the changed SKUs' rows move); built-store check.
`make check`: ruff, format, pyright clean; 235 passed.

**Decisions** (ADR-0008): plan re-derived by both steps; SKUs not reused across cycles;
revision only on SKUs that sold in the revised weeks; extra CSV columns `weeks`, `injected`;
expected_driver `lag_1|rolling_4` kept out of the graph; revision persists in history, price
from the last known week on, SOLD keeps original actuals; model_bump = hyper-parameters only,
persists, AFFECTS all 300 forecast-set products, IN_SOURCE model; theme_momentum stays on
graph SOLD (accepted); Christmas lines = CHRISTMAS theme (1 SKU in the forecast set) + 2010
seasonal sellers (season mean >= 2x year mean); Override.simulated / Planner.simulated = true;
reasons constant per persona; christmas_weeks [38, 50] -> [39, 48] from 2010 only.
`plan_changes` signature: (skus, cycles, sim: SimulationCfg, *, sales=None);
`persona_overrides`: (forecasts, cycle, sim) with extra columns (christmas_line, drop_prior).

**Open (owner)**: stockout_fixer measured FVA -3.1 (hurts), and every as-of-only rule tried
hurts. Proposed fix: make the helping persona an "informed planner" with simulated
private information (moves the forecast part of the way toward the realized actual, with
noise; labeled simulated, uses future data by construction) or accept and report that the
fixer does not help. Also for WP5: the DRAFT `fva/by_planner` drops overrides whose target week
has no SOLD row (n 43-47 of 48); missing SOLD should count as 0 units.

**New queries (for plan §3)**

| Query | Params | Returns |
| --- | --- | --- |
| `load/{changes,change_affects,planners,overrides}` | rows | (write) |
| `sim/clear_changes`, `sim/clear_overrides` | none | (write) |
| `sim/statistical_forecasts` | none | id, sku, cycle, target_week, horizon, value |
| `sim/theme_skus` | theme, skus | sku |
| `sim/changes` | none | id, kind, cycle, sku, magnitude, description, injected, sources, affects |
| `sim/overrides` | none | id, delta_pct, reason, cycle, simulated, planners, forecasts |
| `sim/planners` | none | name, persona, simulated, overrides |
| `forecast/clear_stale_driven_by` (replaces `forecast/clear_driven_by`) | rows (id, drivers) | (write) |

### WP4 fix round (2026-12-05, on 1aae70e, not committed)

- Milestone 1: informed_planner (4th persona) + `sim.override_fva` / `informed_candidates`;
  `sim/statistical_forecasts` now returns `actual` (target-week SOLD, 0 when missing);
  settings: informed_threshold/fraction/noise, stockout_min_delta,
  christmas_derivation_window/baseline_weeks; tests: overrides-never-enter-training,
  `_write_drivers` edge-set replacement, golden harness. Fixture tests green; real rerun next.
- Milestone 2 (done): committed state = 70637d8 WP3, 7d29aa4 WP4, 1aae70e (test_load retry
  test); this round is uncommitted on top of 1aae70e. `ft build --step simulation` rerun (6.1 s;
  cycles not rerun: overrides never enter features or training). Rerun byte-identical; the
  three design personas' overrides and changes.csv unchanged by the fourth persona.
- Counts now: Change 49 (data_revision 24, price_change 24, model_bump 1), AFFECTS 348,
  IN_SOURCE 49; Planner 4; Override 192 = christmas_booster 48, stockout_fixer 48,
  random_tweaker 48, informed_planner 48 (4 per cycle; 2,878 qualifying forecasts:
  actual >= 1.5 x forecast, missing SOLD = 0). `overrides.csv` 192 rows.
- FVA per planner (owner rule: missing SOLD = 0 units; scratch, printed by the step; reported
  FVA comes from WP5): christmas_booster -5.09, stockout_fixer -4.35, random_tweaker -1.49,
  informed_planner +66.19 (by construction). ADR-0011 records the fixer's negative FVA and
  the rule sweep (all 48 cells negative).
- Reviewer notes fixed: (a) `test_write_drivers_replaces_the_edge_set`; (b) fixer minimum
  delta -> `simulation.stockout_min_delta`, elevated_season window / baseline ->
  `model.christmas_derivation_window` / `christmas_derivation_baseline_weeks` (used in
  test_sim); (c) goldens `queries/golden/sim_{changes,overrides,planners,
  statistical_forecasts,theme_skus}.json` ({query, params, limit, total, rows}, first rows by
  the query's ORDER BY) checked by `test_built_store_sim_goldens`; (d) this entry.
- New test `test_overrides_never_enter_features_or_training`: cycles rerun on a store with
  overrides give identical features and forecasts, overrides survive the rerun, and no
  forecast/ module, features/ or forecast/ query, or cycles load query mentions Override or
  ADJUSTS.
- README: short note on the four simulated planners (no numbers).
- `make check` (built store): ruff, format, pyright clean; 350 passed, 2 deselected (llm/cli).

**Plan §3 rows (draft, changed this round)**

| Query | Params | Returns |
| --- | --- | --- |
| `sim/statistical_forecasts` | none | id, sku, cycle, target_week, horizon, value, actual (SOLD qty of the target week, 0 when missing) |

Other WP4 rows unchanged (see the WP4 section above). Owner FVA rule for WP5: a missing SOLD
row for the target week counts as 0 units (the DRAFT `fva/by_planner` still drops them).

## Track D log: WP8 part 1 export, lean store, viewer (merged 2026-12-07)

Moved verbatim from `docs/progress-track-d.md` at merge time.

### 2026-12-07: full store built (stores/tmp/track-d)

`FT_STORE=stores/tmp/track-d uv run ft build` from scratch, exit 0, wall 10:55 (peak RSS 1.3 GB).
Retries 0 in every step.

| Step | Wall | Notes |
| --- | --- | --- |
| base | 53.0 s | embeddings 22.0 s (fastembed model fetched from HF Hub: cache was empty in this worktree), BOUGHT 22.8 s, SOLD 6.8 s; parquet count check all ok |
| cycles | 125.9 s | first cycle 78.2 s (feature build), others 3-7 s; additivity max err 2.31e-14; DRIVEN_BY != 6: 0; IN_CYCLE != 1: 0 |
| simulation | 6.2 s | 49 changes (24 data_revision, 24 price_change, 1 model_bump), 4 planners x 48 overrides; SimCheck clean |
| analogs | 462.7 s | tune 152.7 s on 459 validation launches, forecast 308.5 s; 3,928 cold-start forecasts, 19,640 BASED_ON, in_cycle 0, bad_identity 0 |

Nodes: Change 49, Customer 5,852, Cycle 12, Driver 13, Forecast 18,328, Override 192, Planner 4,
Product 4,707, Source 5, Theme 42, Week 106. Relationships: ADJUSTS 192, AFFECTS 348, BASED_ON
19,640, BOUGHT 480,971, COMPUTED_FROM 13, DRIVEN_BY 86,400, FOR 18,328, HAS_THEME 6,338, IN_CYCLE
14,400, IN_SOURCE 49, MADE 192, REVISES 9,900, SOLD 196,144, TARGETS 18,328. Directory store 44 MB.

### 2026-12-07: export (`ft export`, ADR-0019)

`ft export --out stores/tmp/track-d-export.rl`: relate clone, 6.5 s, counts match.
**Size 46,186,496 bytes = 46.2 MB (44.0 MiB)**: under the 50 MB limit and the 47 MB PCA trigger
(either unit), so no PCA. Without `Product.desc_emb` (measured on a throwaway clone): 15.0 MB, so
the embeddings are ~31 MB of it. Headroom to the trigger is only ~0.8 MB (decimal): re-measure
after WP5 merges.

### 2026-12-07: viewer JSON (`ft export-json`) and viewer/

paths.json 35.4 KB (3 SKUs: 22139, 21916, 21902), fva.json 1.3 KB, cold_start.json 12.7 KB
(23167). JSON from the directory store and from the .rl are byte-identical. Finding: on the real
store no override sits on the same forecast as a logged change in its window (27 override/change
pairs, none in the window), so a demo path takes the override from any cycle of the same SKU and
target week (export/demo_candidates).

### 2026-12-07: tests and check

`tests/test_export.py` (18 tests): export on the fixture graph (clone path, rebuild fallback,
fallback after a failing clone, count mismatch keeps DEST, bad destinations), viewer JSON shape +
byte determinism on the fixture graph and the built store, FVA rows equal `fva/by_planner`,
goldens for `queries/export/*` (`queries/golden/export_*.json`, regenerate with
`python -m tests.goldens_track_d`), viewer page pins Cytoscape and loads the three files, and
4 `store`-marked tests on the exported `.rl` (size < 50 MB, counts = directory store, desc_emb
present, same viewer JSON). `store` tests read `FT_EXPORT_RL` (else the committed store).
`FT_STORE=stores/tmp/track-d FT_EXPORT_RL=stores/tmp/track-d-export.rl make check`: ruff, pyright
clean; **434 passed, 2 deselected (`cli`), 0 skipped**. Query times on the full store: demo_candidates
176 ms, cold_start_candidates 12 ms (rewritten from 1.8 s: LIMIT before the BASED_ON match), path
queries <= 21 ms. `make viewer` serves index, app.js and the three JSON files (HTTP 200); not
checked in a real browser. Cytoscape SRI hash: TODO (needs the file; no download).

### 2026-12-07: lean export step 1: property audit (`ft audit-properties`)

`src/forecasttrail/graph/property_audit.py` + `ft audit-properties [--refs]` list every
(label/type, property) in the store with its references: Cypher reads resolved to the label/type
bound to the variable (queries/**/*.cypher plus Cypher strings in tests/**/*.py and agent code;
UNWIND/WITH aliases skipped; unlabeled variables count for every owner with that key), quoted
keys in agent tools / viewer code, and docs/plan.md §3 lines naming owner and key. On
stores/tmp/track-d: 51 properties; 45 read; 6 unreferenced (written by one load query only):
BOUGHT.qty, BOUGHT.n_orders, SOLD.revenue, SOLD.price, Customer.country, Theme.keywords (theme
matching reads config/themes.toml). These six are `[export] drop_properties` in settings.toml;
the command exits 1 if a drop-list entry is referenced. Notable keeps: Product.price_band
(tests/test_load.py checks it on the built store), Product.is_launch (agent/product), BOUGHT.first_week
(week1, leakage L-a), DRIVEN_BY.feature_value (viewer).

### 2026-12-07: Cytoscape vendored (owner-approved single download)

viewer/vendor/cytoscape.min.js (3.30.2 from jsDelivr, 373,304 bytes, sha256 83e8c54a...ac81) and
viewer/vendor/cytoscape.LICENSE (MIT, same package). index.html loads `vendor/cytoscape.min.js`;
no CDN, SRI TODO removed. README third-party list updated. The file is not executed locally.

### 2026-12-07: clean-build rule (owner) in `ft export`

`graph/build_record.py`: a full `ft build` (every declared step, base included) writes
`<store>.build.json` after its connection closes (steps + SHA-256 of manifest, node/relationship
snapshots and WAL); any `ft build` run first clears it. `ft export` refuses a source without a
record, with a partial-steps record, or whose fingerprint changed (any later write: `ft build
--step`, record_override, the two-writer workload, `relate serve`). Read-only opens keep it valid
(tested). Tests: no record, partial record, record_override and writers_progress writes each
refused, read-only open keeps it. `stores/*.build.json` git-ignored; Makefile help says it.
Lean export implemented: clone to a scratch directory, drop the settings' properties there
(`export/drop_node_property`, `export/drop_rel_property`, dynamic `$(...)` label/type), clone
again to the .rl (compacted); verified: counts equal, properties = source minus drop list.
Rebuild started (`ft build --force`) so stores/tmp/track-d carries a record.

### 2026-12-07: lean export measured (clean rebuild with record)

Clean rebuild `ft build --force` into stores/tmp/track-d: 632.9 s wall, record written.
`ft export --out stores/tmp/track-d-export.rl`: 31 s (clone, drop 6 properties, clone again),
counts and properties verified. **Size 46,186,496 → 43,814,912 bytes (46.2 → 43.8 MB decimal;
44.0 → 41.8 MiB)**: the six dropped properties were only 2.4 MB (integers/floats compress well
in parquet; desc_emb is ~31 MB of the file). Under the 47 MB PCA trigger with ~3.2 MB headroom.
Size limits now use decimal MB (stricter); the CLI prints bytes too.

### 2026-12-07: tests against the lean export (no golden or expectation edited)

Lean .rl cloned to a directory (`relate clone stores/tmp/track-d-export.rl stores/tmp/track-d-lean`)
so the built-store fixture can open it. `FT_STORE=stores/tmp/track-d-lean
FT_EXPORT_RL=stores/tmp/track-d-export.rl pytest -m "not llm and not cli"`: **447 passed, 2
deselected, 0 skipped**, including every built-store golden (base counts, analog, sim, export),
test_agent_tools, test_mcp_server, test_replay, test_cypher_guard (these four use fixture graphs)
and the 4 `store` tests on the lean .rl. Extra check on real data: every read query in queries/
(35, excluding load/fixture/schema/writes) run with real params on the full working store and on
the lean .rl: 33 identical results; only meta/node_property_types and meta/rel_property_types
differ (by the six dropped properties, as intended).

### 2026-12-07: demo story (owner) and override labels

Viewer JSON: every Override is drawn on its own forecast (ADJUSTS to that cycle's Forecast node;
`other_cycle: true` and a dotted "ADJUSTS (other cycle)" edge when it is not the displayed
forecast), its label is "override from cycle <id>: <delta>", and `paths[].overrides` carries
cycle, forecast, on_displayed_forecast, model/final/actual and FVA (|model - actual| - |final -
actual|, missing SOLD = 0). The summary panel says "forecast of cycle X (not the displayed
forecast)". `paths.json.default_sku` = the first path with both story flags; the viewer selects it.

**Video pick (real store stores/tmp/track-d, current explain/change):** SKU **22139** RETROSPOT TEA
SET CERAMIC 11 PC, target week **2011-W40**.
- (a) Cycles **2011-W36 → 2011-W37** (REVISES delta +77.4 units): explain/change's top driver
  rolling_4 (x1.139) names source sales_history and the SIMULATED data revision "late-booked
  wholesale order revises 22139 sales in 2011-W34..2011-W36 (last 3 known weeks) by +52%".
- (b) Cycle **2011-W38**: SIMULATED christmas_booster override +20% on forecast
  22139:2011-W38:2011-W40 (model 102.33 → final 122.80, actual 105): FVA −15.13 units (hurt).
Only other qualifying path: 21916 (W36→W37 revision, W38 christmas_booster override, FVA +15.40).
Recheck after the WP5 merge: explain/change gains a base_value row and drops horizon, which can
change the top-3 rows and so flag (a). JSON now 51.1 KB; .rl and directory store give identical JSON.

### 2026-12-07: round 2 closed

ADR-0019 updated (lean export with audit table, size before/after, clean-build rule, PCA only if
still > 47 MB after WP5 and WP7b, vendored Cytoscape, override labels). Plan §3 row for the drop
queries. `FT_STORE=stores/tmp/track-d FT_EXPORT_RL=stores/tmp/track-d-export.rl make check`: ruff
and pyright clean, **448 passed, 2 deselected (`cli`), 0 skipped**. Not committed.

## WP5 log: explain/FVA queries, E1, E2, E3a, FVA (merged 2026-12-07)

Store: `FT_STORE=stores/tmp/track-a` (base + 12 cycles + simulation: 49 changes, 4 planners,
192 overrides). Branch `wp5` at f9c0c75 (round 1 committed by the coordinator); round 2 below is
uncommitted on top of it.

#### Milestone 1 (2026-12-07): queries final (DRAFT removed)

- `fva/by_planner`: owner rule, a target week without SOLD counts as 0 units
  (`(f)-[:TARGETS]->(w)`, `OPTIONAL MATCH (p)-[s:SOLD]->(w)`, `coalesce(s.qty, 0)`). All 192
  overrides counted, 48 per planner (17 of them have no SOLD row: 1 booster, 5 fixer, 3 random,
  0 informed). Ties broken by `ORDER BY fva, planner, reason`. Columns unchanged.
- `explain/history`: `kind: 'statistical'` filter; anchored on `(:Product {sku})<-[:FOR]-` (the
  `Forecast(sku)` index seek touched all 14,400 forecasts). Columns unchanged.
- `explain/change` (columns unchanged; row semantics extended, ADR-0016):
  - drivers ranked over the union of both forecasts' stored drivers (a driver that left the
    top-5 counts 0 there; the draft only looked at f2's drivers);
  - `horizon` excluded (systematic: every REVISES pair differs in horizon, ADR-0007);
  - plus one `base_value` row (Cycle.base_value delta, source `model`): with the driver deltas it
    completes the log-value decomposition, and it is the path by which a `model_bump` is found
    (base value 4.091 at W34 -> 3.994 at W35; other cycle-to-cycle moves are <= 0.006);
  - `source` comes from `COMPUTED_FROM` even when no Change exists (track C gap);
  - changes: `c1 < Change.cycle <= c2`, AFFECTS `$sku`; OTHER has no lineage, never attributed;
  - anchored on `Forecast.id = sku:c2:week` (plan §3 id contract) and `UNWIND [f1, f2]`
    (the first draft's `WHERE f = f1 OR f = f2` scanned 86k db hits).

PROFILE on stores/tmp/track-a (sum of `actual.db_hits` over the plan tree; one run, warm):

| Query | Params | db hits | execute ms |
| --- | --- | --- | --- |
| explain/history | 22079, 2011-W36 | 49 | 0.3 |
| explain/change | 22079, 2011-W32, W30 -> W31 | 149 | 10.2 |
| explain/change | 22079, 2011-W36, W34 -> W35 | 749 | 8.7 |
| fva/by_planner | - | 15,845 | 5.2 |

Rejected variants: history via `Forecast(sku)` index 14,400 hits / 15 ms; fva with
`WHERE w.iso = f.target_week` on the SOLD expand 20,684 hits / 8 ms; explain/change with
`f = f1 OR f = f2` 86,548 hits / 75 ms.

#### Milestone 2 (2026-12-07): explainer, E3a, FVA

- `src/forecasttrail/explain.py`: Cypher-only explainer (rank_causes over explain/change rows,
  each change once at its largest row; silent = no cause). `experiments/stats.py`: seeded
  bootstrap helpers (unit resampling as count matrices).
- `experiments/e3a.py` (`ft eval e3a`, 20.6 s wall, 2,032 explain/change calls at 8.9 ms):
  results in eval/results/e3a.csv, every scored pair in e3a_cases.csv. Organic false
  attribution is 0 by construction of the query (changes must AFFECT the SKU inside the window);
  the 1,000-pair sample confirms it on the store.
- `experiments/fva.py` (`ft eval fva`, 2.0 s): fva/by_planner point estimates regrouped per
  planner and per reason (agent `regroup_fva`), CIs from per-override errors (sim/overrides +
  sim/statistical_forecasts, same missing-SOLD rule; run-time check that they reproduce the query
  to 1e-9). No new query needed.
- `[eval]` section in config/settings.toml (+ `EvalCfg` in config.py).

#### Milestone 3 (2026-12-07): E1, E2, report

- `forecast/backtest.py` (clean-history rolling-origin backtest, statsforecast baselines; no
  store writes), `experiments/backtest_runs.py` (per-process cache so E2 reuses E1's arm),
  `experiments/e1.py`, `experiments/e2.py`, `experiments/report.py` (report sections rendered
  from the CSVs; `steps.write_report` appends them, index table kept). statsforecast 2.1.1 was
  already a dependency (pyproject `statsforecast>=2.0`); nothing added.
- `ft eval e1 e2 e3a fva` on track-a: 2 min 13 s wall (E1 ~100 s: 79.5 s LightGBM backtest, of
  which most is building features + theme_momentum queries, 18.8 s baselines; E2 10.3 s for the
  12 ablation refits; E3a ~20 s; FVA 2 s). E4 was not rerun (its CSVs are kept; it needs the
  track-B analogs).
- explain/change: a change is listed only on a driver whose input moved (feature_value differs,
  or unknown on one side). With "unknown = not moved" price recall fell to 0.08 (price usually
  enters the top-5 only after the change), so unknown counts as moved; `sku_age`/`lag_52` still
  carry some revisions when they enter the top-5 (coincidental source match). E3a reports
  "via expected driver" (WP4 ground truth) next to top-1/top-3 for that reason.

#### Milestone 4 (2026-12-07): goldens, tests, ADRs

- Goldens: `queries/golden/explain_history_22079_W36.json`, `explain_change_{revision_15056BL,
  price_85123A,bump_22079,organic_20961}.json`, `fva_by_planner.json` (format of sim_*.json:
  query, params, total, rows; floats 6 decimals; trailing newline). Writer `tests/goldens_wp5.py`
  (`FT_STORE=stores/tmp/track-a uv run python -m tests.goldens_wp5`).
- Tests: `tests/test_wp5.py` (goldens, explainer on the fixture graph incl. horizon exclusion,
  model change via base_value, moved-input rule, organic pair with no model attribution on the
  fixture and on the store, E3a scoring on a synthetic ground truth, organic false attribution,
  bootstrap, ablation table, registration, report rendering); `tests/test_fixture_graph.py`
  (explain/change rows incl. base_value, source without change, FVA missing-SOLD test);
  `tests/test_agent_tools.py` and the replay fixture `tests/fixtures/replay/fixture_planner.json`
  updated for the base_value row.
- ADR-0016 (explain/change attribution), ADR-0017 (E3a scoring), ADR-0018 (backtest protocol and
  bootstrap units).
- To fold into docs/plan.md §3 (not edited here): explain/change row semantics (3 drivers without
  horizon + base_value row); columns of all three queries unchanged.

#### Done (2026-12-07)

- Final `ft eval e1 e2 e3a fva` on track-a: 2 min 19 s wall (E1 LightGBM 89 s + baselines 17 s,
  E2 9 s, E3a 19 s at 9.3 ms per explain/change call, FVA ~2 s); e3a.csv identical byte for
  byte across two runs. `eval/report.md` has E1, E2, E3a, FVA (with CIs) and an E4 section from
  the existing e4.csv. A full `ft eval` (incl. E4) was not run in WP5.
- `FT_STORE=stores/tmp/track-a make check`: ruff + pyright clean, 433 passed, 1 skipped (analog
  cold-start counts: no analogs step on track-a), 2 deselected, 44 s.

### Round 2 (review FAIL on by-construction E3a numbers; owner decisions A-C)

#### R2 milestone 1: protocol
- ADR-0020 (counterfactual effect sizes, decoys, reporting) written before any computation.

#### R2 milestone 2: counterfactual effects and decoys implemented
- `forecast/counterfactual.py`: refit per cycle (cycles-step recipe), RefitError unless
  max |refit/stored - 1| <= eval.e3a_refit_tolerance; measured 0.0 on all 12 cycles
  (eval/results/e3a_refit.csv). SKU changes: same booster, rows rebuilt without the changes
  booked at c; bump: pre-bump settings fitted on the same rows.
- Decoys: `queries/eval/decoy_changes.cypher` (write) and `eval/decoy_count.cypher`; written only
  into a temp copy of the store under stores/tmp (removed after E3a); E3a refuses to run if the
  store it reads holds decoys. Ground truth eval/results/e3a_decoys.csv.
- New [eval] keys: e3a_sample_seed, e3a_effect_threshold, e3a_refit_tolerance,
  e3a_decoys_per_kind, e3a_decoy_revision_offset.
- `ft eval e3a`: 1 min 48 s (explain 20.6 s, refits 80.4 s, decoys 5.7 s). Findings: decoy
  revisions are named 89% of the time (source-level lineage), +0% price decoys 21% (the price
  driver moves organically with weekly prices).

#### R2 milestone 3: report, tests, checks (done)
- `experiments/report.py`: E3a section = raw (round-1) table + stratified table + decoy table;
  the organic line is an "implementation check (0 by construction)"; per-kind sentence on what
  top-1 measures; "By construction" sentences for base_value model detection (E3a) and the
  informed planner (FVA). Typed numbers removed: horizons (E1) and scored weeks (E4) come from
  the CSVs, target weeks / bump window / thresholds / decoy settings / refit check are e3a.csv
  columns, the zero-rate bound is -ln(1 - ci_level)/n. Table cells escape `|`.
- Tests (tests/test_wp5.py, +6): decoy offset validation, seeded decoys with distinct SKUs,
  decoys written only into a scratch copy (copy removed, source has 0), built store has no
  decoys, stratify/decoy_summary, attach_effects guard.
- `ft eval e3a fva`: 1 min 38 s; e3a.csv and e3a_decoys.csv byte-identical to the previous run.
- `FT_STORE=stores/tmp/track-a make check`: ruff + pyright clean, 441 passed, 1 skipped,
  2 deselected (44 s).
- queries/README.md gets an `eval/` row; plan §3 should add `eval/decoy_changes` (write, rows:
  id, kind, cycle, sku, magnitude, description, source) and `eval/decoy_count` (-> n).

### Round 3 (review of c7591d3: FAIL, counterfactual.py untested)

#### R3 milestone: counterfactual tests, decoy refusal, report lines (done)
- `forecast/counterfactual.py` split into `refit_cycle` (cycles-step recipe), `check_refit`
  (RefitError beyond eval.e3a_refit_tolerance) and `cycle_effects(..., refit=None)` (reuses a
  refit when given); `CycleEffects` carries diagnostics (rows with/without the cycle's changes,
  SKU counterfactual for all SKUs, bump model and rows). Behaviour unchanged: e3a.csv numbers
  identical to round 2 (only 4 new columns).
- `tests/test_counterfactual.py` (built store, skipped without simulation; one cycle: the
  model_bump cycle, which also has revisions and price changes): (a) refit = stored within
  tolerance; (b) stored x 1.001 -> RefitError (refit reused, no extra fit); (c) feature diff only
  on changed SKUs, lags/rolling (not lag_52) for revisions, price only for price changes;
  (d) counterfactual = stored exactly for unchanged SKUs; (e) bump: configured (pre-bump)
  settings, the same prediction rows object, effects for every forecast. ~65 s (one refit + the
  pre-bump fit + theme_momentum queries).
- `experiments/e3a.assert_no_decoys` (used before reading the store and after the scratch run, on
  the source store); `test_decoys_are_written_only_into_a_scratch_copy` asserts the refusal on
  the scratch copy and that the source is unmodified. `scratch_store` docstring: the forbidden
  check is defence in depth.
- Report: derived sentence on price changes with effect exactly 0 (10 of 66 pairs, 4 changes,
  4 still named top-1, from e3a.csv columns); sentence that decoys are never applied to data, so
  the offset only matters for week-level lineage. ADR-0020 accepted, runtime 72-80 s measured.
- `ft eval e3a`: 1 min 44 s. `FT_STORE=stores/tmp/track-a make check`: ruff + pyright clean,
  446 passed, 1 skipped, 2 deselected (88 s; +65 s from the counterfactual tests).

## E4 docs round log (merged 2026-12-07)

Owner decisions 2026-12-07: analytic decomposition of the day-0 gain, negative week-1 customer
finding, one pre-committed sensitivity row ("themes forced on").

#### Milestones
- [x] Phase 1 (docs only, no runs): ADR-0005 section "What the day-0 gain comes from" with
  (a) decomposition, (b) negative finding, (c) pre-commitment of the sensitivity row; design doc
  query 4 marked as an explored option. Committed alone as 67727a3 before any run.
- [x] Phase 2 code: `analog.sensitivity_themes_forced = true` (flag only; the weight is the
  smallest nonzero `grid_w_theme`, derived in code); `method.forced_theme_weight`,
  `themes_forced_params` (dataclasses.replace of w_theme only), `evaluate(..., sensitivity=)`
  (day-0 rows of method `analog_themes_forced`, same pools and `analog/day0` query),
  `sensitivity_table` (CIs and paired differences vs full method and vector-only kNN, same seeded
  draws as `bootstrap_table` via `bootstrap_draws`). `experiments/e4.py` appends the row to e4.csv.
  `report.py`: only `_e4` changed (tuned values line, decomposition sentence, negative finding,
  sensitivity table; sentences are emitted only when the CSV satisfies their conditions).
- [x] Phase 2 tests: `tests/test_e4_sensitivity.py` (config wiring; params change only w_theme;
  the row leaves tuned params, the other long rows and the main table unchanged).
- [x] Phase 2 run: `uv run ft eval e4` on stores/planning (FT_STORE unset), wall 6 min 04 s
  (tuning 123.0 s, test evaluation incl. the row 246.5 s). The six main E4 rows are identical to
  the previous e4.csv. eval/report.md regenerated by `ft eval`.
- [x] ADR-0005 results note (qualitative, numbers only in report.md/e4.csv).
- [x] `make check` (FT_STORE unset): ruff + pyright clean, 488 passed, 4 skipped (export tests, no `.rl`), 2 deselected, ~2 min.

## WP5.3 log: week-level lineage, ADR-0022 (merged 2026-12-07)

Worktree ft-wp5-lineage, branch wp5-lineage (HEAD 93ec749 = ADR-0022). Working store:
stores/tmp/lineage. No commits by the agent.

#### Milestones
- [x] M0 (2026-12-07) Baseline full build of stores/tmp/lineage started (pre-lineage code), for G0
  and the spike. Log: scratchpad build1.log.
- [x] M1 Spike (relate-db 1.5.0, in-memory store): `date - duration({weeks: n})`,
  `date + duration({weeks: -52})`, `$n` and expression arguments, year boundary (2010-W52 ->
  2011-W01) and range filters on Week.start all compile and are correct: 13,310 (week, n) pairs,
  n in -60..60, 0 mismatches vs Python. Path taken: **derived windows (option 3)**; the
  materialized READS fallback is not used. Pinned by tests/test_lineage.py.
- [x] M2 Section 1: `features.input_matrices` / `matrix_features` factored out of build_features
  (shared); `sim.change_specs`/`apply_specs` (apply_changes unchanged in behaviour);
  `sim/lineage.py` change_alters (diff with-all minus without-one; decoys diffed against with-all);
  `load/change_alters` written by the simulation step; `sim/change_alters` read-back query.
  Real plan: 210 ALTERS edges (54 qty, 156 price), every real change has >= 1, bump none.
- [x] M3 Section 2: `features.driver_reads` + `DriverReads.contains`; load/drivers sets
  read_anchor/read_from/read_to (cycles.driver_rows); `explain/driver_reads` query.
- [x] M4 Section 3: `queries/explain/change_lineage.cypher` (params sku, week, c1, c2, eps);
  explain/change untouched; `explain.explain_pair_lineage` (not wired into any caller).
- [x] M5 tests/test_lineage.py (spike pin, driver_reads, G1 exactness, ALTERS diff, fixture
  lineage + leakage, no features/forecast query reads ALTERS/read_*, built-store G2 + goldens);
  tests/params_lineage.py, tests/goldens_lineage.py. Review notes fixed in
  tests/test_counterfactual.py and report wording. G1 test passes (3 cycles x 4 SKUs x 61 weeks).
- [x] M5b E3a: second arm in experiments/e3a.py + experiments/e3a_lineage.py; outputs
  e3a_lineage.csv, e3a_lineage_cases.csv, e3a_readweek_decoys.csv; e3a.csv/e3a_cases.csv/
  e3a_decoys.csv/e3a_refit.csv unchanged in content (G0 checked in-run against the previous
  files). Report renderer `_e3a_lineage`. New eval query `eval/pair_driver_deltas`.
- [x] M6 Rebuild of stores/tmp/lineage with lineage code: 9 m 39 s, clean build record written.
  Goldens queries/golden/lineage_*.json written (tests/goldens_lineage.py).
- [x] M7 `FT_STORE=stores/tmp/lineage uv run ft eval e3a` (~2 m 05 s): G0, G2, G3 pass (G1 is the
  test). S1 fails for data_revision, holds for price_change; S2 fails on 1 model_bump pair
  (organic identical). All lost material TPs: carried only by a non-reading driver (sku_age 8,
  lag_52 1, theme_momentum 1). ADR-0022 phase-B note appended. Callers NOT switched.
- [x] M8 tests/test_eval_fingerprint.py: passed, 533 s (8 m 53 s) for the full non-LLM eval
  (e1, e2, e3a, fva, e4) on stores/tmp/lineage; build record still valid. > 2 min, so it is
  `@pytest.mark.slow` (marker registered in pyproject.toml), `make test`/`make check` exclude
  slow, new `make test-full`/`make check-full` include it (still not llm/cli). CI
  (.github/workflows/ci.yml, `-m "not llm and not cli"`) left unchanged: the test skips there
  (no built store). `FT_STORE=stores/tmp/lineage make check`: ruff/format/pyright clean,
  508 passed, 4 skipped (export .rl), 3 deselected, 2 m 22 s.
- [x] M9 `FT_STORE=stores/tmp/lineage make check-full`: lint/format/pyright clean, 509 passed,
  4 skipped, 2 deselected (llm, cli), 11 m 33 s. Final report sent. Nothing committed.

#### Owner additions (2026-12-07)
1. E3a must open its source store read-only. Finding: every source-store open in experiments
   already goes through `ctx.read_store()` (read_only=True). The writable `open_store(path)` in
   `e3a._write_decoys` opens the **scratch copy** (`scratch_store`, a fresh temp dir; the
   coordinator allowed it to stay writable). No other writable open in an experiment path.
2. tests/test_eval_fingerprint.py: full non-LLM eval into tmp_path, then
   `clean_build_problems(store, BUILD_STEPS.names) == []`. Store: working store, else
   stores/tmp/lineage, only with a valid record; skips otherwise. Runtime -> decides slow marker
   (> 2 min: `@pytest.mark.slow`, excluded from make check, new `make check-full`).

#### Decisions not in the ADR (flag to reviewer)
- Read-week decoys: distinct SKUs (as ADR-0020); scored on the transition's pairs with a read
  driver |delta shap| > eps; the bump transition counts as "a real change booked on the SKU"
  (model_bump AFFECTS every SKU), so it is excluded. Scored in their own scratch copy so they
  cannot touch the ADR-0020 decoy scoring (G0).
- Lost-TP reasons are computed per pair (material, old top-1 hit, new top-1 miss) from the new
  arm's rows: no top-3 driver reads an altered week / a reader is there but |delta| <= eps /
  still named but ranked below another cause.
- Goldens for write query load/change_alters are via its read-back `sim/change_alters`.

## WP7b log: agent integration (merged 2026-12-08)

Worktree `../ft-wp7b`, branch `wp7b` (from main c01edc1), store `FT_STORE=stores/tmp/wp7b`.
Log, newest milestone last. A resumed run continues from the "Next" line of the last milestone.

#### Plan (2026-12-07)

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

#### Milestones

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

## Explanation evidence log: MOVED effect edges, ADR-0023 (merged 2026-12-08)

Worktree `../ft-moved`, branch `moved-effect` (ede9cd9: WP5.3 + WP7b + E4 follow-ups on main
63a8efd), store `FT_STORE=stores/tmp/moved`. Owner request 2026-12-07 (docs/plan.md "WP5.3":
done right after WP7b because lineage failed S1/S2). Log, newest milestone last.

#### Plan

1. ADR-0023 (MOVED edge, ADR-0020 effect scale, where it is written, explain output shape).
2. `load/moved` + `sim/moved`; the simulation step computes `counterfactual.change_effects`
   (E3a's code, not reimplemented) and writes the nonzero effects.
3. Both explainers return `{description, effect}` items; tool `change_effects`, MCP, `ft explain`,
   `make demo` print "moved this forecast ×r"; viewer JSON `evidence` + MOVED edges.
4. Leakage test covers MOVED; plan §3 + design.md rows; goldens; store tests; G0 (E3a CSVs).

#### Milestones

### 2026-12-07 code and fixture tests

- Done: plan items 1-4 except the built-store numbers below. Fixture graph gains 3 MOVED edges
  (one forecast of 85123A left without, to exercise "no measurable effect").
- Coordinator addition (WP7b review): v2 callable, v1 default. `[agent] explain_queries` gains
  `v2 = "explain/change_lineage"`; `agent.tools.EXPLAIN_PARAMS` maps each version to its extra
  query params (v2: `eps` = `[explain] lineage_epsilon`); the "v2 unavailable" test is now
  `test_explain_v1_is_the_default_and_v2_is_callable` (tool, agent tool, MCP, `ft explain
  --version v2`) and the default-switch test checks that v2 runs everywhere (incl. `make demo`).

### 2026-12-07 built store `stores/tmp/moved` (clean full `ft build --force`)

- Build: 10 m 35 s in all (the previous clean build of the same code without MOVED: 9 m 55 s).
  The MOVED part of the simulation step: 92.8 s (12 cycle refits, max |refit/stored - 1| =
  0.00e+00; E3a's refits in the same session: 75.1 s).
- Edges: 1,375 MOVED, nonzero of 1,392 counterfactual effects (17 exact zeros, no edge):
  data_revision 96 (24 changes), price_change 79 (20 of 24 changes; 4 price changes moved no
  forecast of their cycle: 84077 W30, 21485 W31, 20717 W33, 22059 W33), model_bump 1,200 (1).
  Ratio value / value_cf: data_revision median 1.12 (0.84-1.50), price_change 0.99 (0.76-1.41),
  model_bump 0.91 (0.26-2.25). No decoy in the store (decoys exist only in E3a scratch copies).
- Goldens: 6 changed, each only in its `changes` items (string -> {description, effect}):
  explain_change_{revision_15056BL,price_85123A,bump_22079} and the three lineage_change_*
  twins; effects 0.136977, -0.247929, -0.330024 equal e3a_cases.csv's effect column. Organic
  goldens unchanged (no change named).
- G0: E3a run into a scratch copy of eval/results: e3a.csv, e3a_cases.csv, e3a_decoys.csv,
  e3a_lineage_cases.csv, e3a_readweek_decoys.csv, e3a_refit.csv byte-identical; e3a_lineage.csv
  differs only in its four wall-clock seconds columns (as on every run).
- `ft audit-properties`: MOVED.effect 1,375 values, read by explain/change, change_lineage and
  sim/moved -> keep; the drop list is unchanged.
- Demo (22139, 2011-W40, W36 -> W37): "logged change: Simulated: late-booked wholesale order
  revises 22139 ... by +52% / counterfactual effect: this change moved this forecast ×1.37
  (+37.1%)". Viewer JSON (scratch export) shot (a): evidence data_revision via sku_age, effect
  0.2704, ratio 1.3706, MOVED edge to 22139:2011-W37:2011-W40.
- Not done here (ADR-0019 rule: viewer/data and the .rl come from the same clean store): the
  committed `stores/forecasttrail.rl` and `viewer/data/*.json` still predate MOVED; regenerate
  both with `make export && make export-json` from a clean build after merge.

### 2026-12-07 checks (FT_STORE=stores/tmp/moved)

- `make check`: ruff + pyright clean; 633 passed, 4 skipped (the 4 `.rl` export tests: no
  `stores/forecasttrail.rl` in this worktree), 4 deselected.
- `make check-full`: 634 passed (incl. the slow full-eval build-record test), same 4 skipped.
- `uv run pytest -m cli`: 3 passed.
- Side fix: `test_demo_cli_on_the_built_store` failed on any built store at 80 columns (FVA
  table cut "christmas_boo…"); the demo's planner/reason column no longer wraps.

### 2026-12-08 review fix (blocking): effect labelled with its cycle

- In a window wider than one cycle the effect is on the forecast of the cycle where the change
  entered, not the explained one (e.g. 15056BL W33, W30 -> W32: 0.2021 is the W31 forecast's).
  `changes` items now carry `effect_cycle` (and `joint_with`, a guard for several non-bump changes
  of one SKU in one cycle; 0 under the current plan, ADR-0008). Text: "moved this forecast ×r"
  only when effect_cycle = c2, else "moved the 2011-W31 forecast (where the change entered) ×r";
  same in `ft explain`, `make demo`, the tool fields, the MCP/agent docstrings and the viewer.
- Tests: wording (pure + fixture), the W30 -> W32 window on the built store (v1 and v2).
  Goldens: the same 6 files, only the two new keys added. ADR-0023 updated.
