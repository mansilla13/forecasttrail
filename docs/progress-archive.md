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
