# ForecastTrail execution plan

Source of truth for scope and acceptance criteria: `docs/design.md` (section "Build plan and
Claude Code work packages"). This file says **who does what, in which order, on which branch and
store**. If the two disagree, the design doc wins and this file is fixed.

Each **AC** line is copied verbatim from the design doc's "Done when" column. "Known
invariants" come from the stubs' docstrings in `src/forecasttrail/` and the design doc's
"Statistical care" section; they are binding too.

## 1. Dependency graph

```text
WP0 scaffold (done)
  │
WP1 ingest + clean ──► data/processed/*.parquet (committed)
  │
WP2 base graph + embeddings ──► stores/planning/ (base) + load queries + golden counts
  │
SEAM  (orchestrator, ~1 h): freeze schema, query column contracts, CLI/eval registration,
  │    store-path override, fixture store.  Merged to main before any track branches.
  │
  ├── Track A ─ WP3 cycles/LightGBM/SHAP ─► WP4 simulation ─► WP5 explain + FVA queries, E1–E3a
  │             (WP4 pure functions plan_changes/apply_changes can start alongside WP3)
  │
  ├── Track B ─ WP6 analogs (day0/week1) + cold-start curve + E4
  │
  └── Track C ─ WP7a tool layer, replay format, MCP server, run_cypher guard (fixture store)
                │
  merge A, B, C ┘
  │
WP7b integration: tools on the real store, planner + override agents, recorded replay,
  │                two-writer demo via `relate serve`
  │
WP8 export (.rl) + viewer (+ E3b with the local model if time allows; E3c dropped)
  │
WP9 README (numbers from `make eval`), video script, Devpost
```

Corrections to the initial view:

1. **A seam step is needed between WP2 and the tracks.** All three tracks would otherwise edit
   `cli.py` (`ft build`, `ft eval`), the Makefile, `schema.cypher` and `config.py` and conflict at
   merge. The seam commits, on main: `ft build`/`ft eval` as registries that each package adds a
   step to; a store-path override (`FT_STORE` env var or `--store` option) so tracks build into
   `stores/tmp/<track>/`; the `Forecast` node contract shared by WP3 (`kind:'statistical'`) and WP6
   (`kind:'cold_start'`); the return-column contracts in §3; a small fixture store for Track C.
2. **WP4 is not strictly after WP3.** `plan_changes`/`apply_changes` are pure DataFrame functions
   and feed the cycle inputs; only `persona_overrides` needs WP3's forecasts. The track stays
   sequential (one subagent at a time), but WP3 must call `apply_changes` from the start so
   cycles are not rebuilt twice.
3. **WP6 depends on WP2 only** (products, embeddings, `BOUGHT.first_week`), not on WP3. Its only
   coupling with Track A is the shared `Forecast`/`Cycle` contract, fixed in the seam.
4. **Track C depends on query contracts, not on query results.** It codes against the frozen
   columns in §3; WP5 may change a query's body but not its columns without telling the
   orchestrator.
5. **E3 splits:** E3a (Cypher-only) needs WP4 ground truth + WP5 queries (Track A). E3b/E3c
   need the agent (WP7b), so they move to WP8. Owner 2026-12-07: no API key; E3b runs with the
   local model only if time allows after the must-haves; E3c is dropped.
6. **FVA** needs WP4 personas and WP5's `fva/by_planner` query: Track A, WP5.

## 2. Work packages

Owner = subagent in `.claude/agents/`. Every WP ends with: reviewer PASS, `make check` green on
main after merge, entry in `docs/progress.md`, commit.

### WP1: Ingest and clean
- **Owner:** data-engineer · **Branch:** main (sequential)
- **Inputs:** `data/raw/online_retail_II.xlsx` (already present, 45.6 MB), `[data]` and `[scope]`
  in settings.toml.
- **Scope (design doc):** Ingest: download, clean, weekly aggregation, scopes.
- **Outputs:** cleaning rules in `ingest/clean.py` (design doc location; re-exported from
  `ingest/__init__.py`); `ft data` / `make data` (skipped if processed files exist);
  `data/processed/{weekly_sales,products,customer_product}.parquet` plus the scopes (forecast
  set, launch set with validation/test split, `is_launch`); `data.raw_sha256` filled;
  provenance table in `data/README.md`.
- **Known invariants:** cleaning rules 1–6, each with its own unit test; `clean_transactions`
  is pure.
- **AC:** Cleaning rules each have a unit test; processed parquet committed; row counts logged in
  `data/README.md`
- **Proving test:** `tests/test_ingest.py` (one test per rule on hand-made frames, purity,
  schema of each output) + `make data` run log with row counts per rule.

### WP1.1: Ingest amendments (decided 2026-12-04, before WP2)
- **Owner:** data-engineer · **Branch:** main · reviewed by a fresh reviewer before WP2.
- **Changes:**
  - Cleaning rule 7: drop exact duplicate rows (all source columns equal). ADR-0004.
  - `price_band` = band of the qty-weighted median unit price over the product's first
    `data.price_band_weeks` (= 2) weeks with sales, i.e. known at launch; band edges over those
    launch-window medians. Replaces the whole-period median (leakage rule 3c).
  - `products.curve_complete` (date) = `first_sale` + `analog.curve_weeks` weeks: the date on
    which the product's whole 8-week curve is known (feeds leakage rule 3b).
  - Recompute forecast set and launch set; regenerate parquet, provenance, data/README.md.
- **AC (orchestrator, from the decisions):** rule 7 has a unit test; ADR-0004 written;
  `price_band` uses only the first 2 selling weeks (test: changing later prices does not change
  the band); `curve_complete` tested; provenance and README regenerated; changes in forecast and
  launch sets reported.

### Leakage rules (decided 2026-12-04): binding acceptance criteria for WP2, WP3, WP6
| # | Rule | WP | Proving test |
| --- | --- | --- | --- |
| L-a | Every `BOUGHT` edge carries `first_week`. Week-1 analog scoring counts only customers whose `BOUGHT.first_week` < the new product's launch week, both for shared customers and for the analog's customer total (`p_customers`) | WP2 (property on every edge), WP6 (query + test) | WP2: no `BOUGHT` without `first_week`. WP6: fixture where a late customer would change `shared_customers` or `p_customers`; assert it does not |
| L-b | An analog is eligible only if `first_sale` + 8 weeks <= the new product's launch date (its whole curve was known at launch). Enforced in the `SEARCH` filter as a range on `Product.curve_complete`, declared in the vector index `WITH [...]`, and in a test | WP2 (property + index), WP6 (queries + test) | WP2: schema declares it; WP6: candidate with `curve_complete` one day after launch is excluded from day-0 and week-1 results |
| L-c | `price_band` = band of the median unit price over the product's first 2 weeks of sales | WP1.1 | Changing prices after week 2 leaves the band unchanged |
| L-d | The ingest pipeline passes the pre-cycle cutoff to the forecast-set selection | WP3 | `build_tables` on a frame crossing `cycles.first` asserts membership |

### WP2: Base graph and embeddings
- **Owner:** data-engineer (+ graph-engineer review of load queries) · **Branch:** main
- **Inputs:** WP1 parquet, `schema.cypher`, `[embeddings]`.
- **From WP1:** `weekly_sales` is a dense grid (qty 0 rows): load `SOLD` only for `qty > 0`
  (196,144 edges). 4,707 products and 480,971 customer-product pairs exceed the doc's estimates:
  measure the `.rl` size against the 50 MB budget during WP2, before the tracks start.
- **Leakage rules L-a, L-b apply** (see table above): every `BOUGHT` has `first_week`;
  `Product.curve_complete` and `launch_price` (> 0) are loaded; the `product_desc` vector index
  declares `WITH [p.first_sale, p.launch_price, p.curve_complete]` (done in schema.cypher, ADR-0005). `BOUGHT.qty`/`n_orders` are whole-period
  totals: loaded, documented as such, never used for launch analogs.
- **Dates must load as Cypher `DATE` (review finding, must do):** pandas Timestamps load as
  `LOCAL DATETIME`, and comparing them with a `date` `$launch` inside `SEARCH` silently matches
  nothing (day0 would return zero analogs, no error). Load `first_sale`, `curve_complete`,
  `Week.start` as `DATE` (`.dt.date` or `date()` in the load query); pass `$launch` as
  `datetime.date`; test the stored type and that day0 returns analogs for a real launch.
- **Outputs:** `queries/load/*.cypher`; `ft build --step base`; store with Product, Customer,
  Theme, Week, SOLD, BOUGHT, HAS_THEME; `Product.desc_emb` (384-d); golden counts.
- **AC:** Store builds from scratch in < 10 min; node/rel counts match the parquet; `SEARCH`
  returns sensible analogs for 5 hand-picked SKUs
- **AC (owner, 2026-12-04): dates are DATE.** Every date property in the graph is stored as Cypher
  `DATE`, not `LOCAL DATETIME` (`Product.first_sale`, `Product.curve_complete`, `Week.start`,
  and any other). Tests: one queries the built store for each date property's stored type
  (fails on any non-DATE value), so WP3/WP6 can't reintroduce the mismatch; one checks that
  real launch SKUs get non-empty day-0 analogs (`analog/day0` with `$launch` as `datetime.date`).
- **AC (owner, 2026-12-04): idempotent writers.** Load queries use `MERGE` on unique ids (not
  `CREATE`) for nodes and relationships, so a retried transaction can't create duplicates. Test:
  loading the same batch twice leaves node and relationship counts unchanged.
- **AC (orchestrator):** L-a and L-b properties present and tested; report build time,
  node/rel counts per label/type vs parquet, size of a test `.rl` exported from the store
  (limit 50 MB, target < 25 MB), and the 5-SKU spot check with descriptions.
- **Proving test:** timed `ft build --step base` log; `tests/test_load.py` (load a fixture parquet into `:memory:`, counts, every
  Product has `first_sale`, `price_band`, `desc_emb`; idempotent re-run); `queries/golden/`
  counts for the full store, compared with parquet row counts; analog spot check for 5 SKUs
  recorded in `docs/progress.md`. Measure `SOLD`/`BOUGHT` sizes (design doc "Size budget").

### SEAM: Integration seams (orchestrator, before branching)
- **Outputs:** step registry in `cli.py` for `build`/`eval`; store override; `docs/plan.md` §3
  contracts; `tests/fixtures/` fixture store builder; ADR for the store override.
- **Proving test:** `make check`; `ft build --store stores/tmp/x --step base` works.
- **Done 2026-12-04:** registries in `src/forecasttrail/steps.py` (not cli.py; tracks add a module
  per slot), `FT_STORE`/`FT_RAW_DIR` (ADR-0006), fixture graph `tests/fixtures/trail.py`. §3
  query-column contracts unchanged; Forecast contract paragraph extended (IN_CYCLE rule, conventions). Details in docs/progress.md "SEAM".

### WP3: Planning cycles, model, SHAP (Track A)
- **Owner:** forecasting-scientist · **Branch:** `track-a` · **Store:** `stores/tmp/track-a/`
- **Inputs:** base store copy, WP1 parquet, `[cycles]`, `[model]`, `features/theme_momentum`.
- **Outputs:** `forecast/` implemented; 12 Cycle nodes; Forecast nodes (h=1–4, p10/p50/p90)
  linked by `REVISES`, `FOR`; `DRIVEN_BY` top-5 + OTHER; Driver→Source edges.
- **Known invariants:** no feature after `as_of`; base_value + Σshap (incl. OTHER) == log
  prediction (1e-6); same seed → identical forecasts.
- **AC:** 12 cycles written; for every forecast, base + Σ SHAP equals the prediction within
  1e-6 (test); leakage test passes
- **AC (orchestrator):** L-d test added.
- **Day-2 decisions to record (ADR):** direct strategy (one model per horizon vs horizon as a
  feature); quantiles (two quantile models vs conformal residuals).
- **Proving test:** `tests/test_forecast.py`: leakage (perturb post-as_of data, assert no
  change), additivity on every written forecast, determinism (two runs, equal).

### WP4: Simulation (Track A)
- **Owner:** forecasting-scientist · **Branch:** `track-a`
- **Inputs:** WP3, `[simulation]`.
- **Outputs:** `sim/` implemented; `data/ground_truth/changes.csv`, `overrides.csv`;
  Change (`injected=true`), Planner (`persona`), Override nodes with `AFFECTS`, `IN_SOURCE`,
  `MADE`, `ADJUSTS`.
- **AC:** Every injected change is in the graph and in `changes.csv`; seeded rerun gives
  identical output
- **Proving test:** `tests/test_sim.py`: seeded determinism, counts per cycle match config,
  every simulated node labeled, `apply_changes` only touches its cycle.

### WP5: Explain and FVA queries, E1–E3a (Track A)
- **Owners:** graph-engineer (queries, goldens, PROFILE) then forecasting-scientist (E1, E2,
  E3a, FVA scripts) · **Branch:** `track-a`
- **Outputs:** `explain/change`, `explain/history`, `fva/by_planner` final (DRAFT removed) with
  goldens; `src/forecasttrail/experiments/{e1,e2,e3a,fva}.py` (registered with `@experiment`);
  `ft eval` writes `eval/results/*.csv` and `eval/report.md`.
- **AC:** Golden tests in CI; `eval/report.md` has E1, E2, E3(a) with CIs
- **Proving test:** golden tests; E3a scored against `data/ground_truth/changes.csv`;
  bootstrap CIs present in report.

### WP6: Analogs and E4 (Track B)
- **Owner:** forecasting-scientist (method, E4) + graph-engineer (analog queries, PROFILE)
  · **Branch:** `track-b` · **Store:** `stores/tmp/track-b/`
- **Inputs:** base store copy, `[analog]`, validation/test launch windows.
- **Outputs:** `analog/` implemented; `Forecast {kind:'cold_start'}-[:BASED_ON]->Product`;
  `src/forecasttrail/experiments/e4.py` (day0 vs week1 vs simpler baselines, bootstrap CI).
- **Known invariants:** tune on validation launches only, report on test only; every candidate
  has `first_sale < launch`.
- **Leakage rules L-a and L-b are acceptance criteria** (table above). `analog/day0` already
  filters `p.curve_complete <= $launch` inside `SEARCH`; WP6 brings `analog/week1` in line (L-a:
  `first_week < launch week` for shared customers and `p_customers`; L-b: `curve_complete`).
  Never use `BOUGHT.qty`/`n_orders`.
- **Scoring (ADR-0005):** `sim + w_theme * shared_themes - w_price * |log(launch price ratio)|`;
  `price_band` is display-only. Tune `w_theme`, `w_price` on 2010 launches only.
- **AC:** E4 table for day 0 and week 1 vs both baselines; tuning used 2010 launches only (test)
- **Proving test:** `tests/test_analog.py`: leakage test on candidates, curve sums/shape,
  tuning never reads test launches.

### WP7a: Agent groundwork (Track C)
- **Owner:** agent-engineer · **Branch:** `track-c` · **Store:** fixture only
- **Outputs:** `agent/tools.py` (all read tools + `record_override`) against §3 contracts;
  `run_cypher` guard (read-only connection, row cap, timeout, rejects writes); replay format +
  player; MCP server skeleton.
- **Proving test:** `tests/test_agent_tools.py` on the fixture store; replay round-trip test;
  `run_cypher` rejects `CREATE`/`MERGE`/`DELETE`/`SET`, honors cap and timeout.

### WP7b: Agent integration
- **Owner:** agent-engineer · **Branch:** main (after A, B, C merged)
- **Outputs:** PydanticAI planner + override agent; `make demo` (no key, no LLM);
  `make writers` two-writer demo through `relate serve`; `forecasttrail-mcp` as the primary
  AI-agent path.
- **AC (WP7, covers 7a + 7b):** `make demo` works with no key; two-writer invariant test passes;
  MCP config snippet tested in Claude Desktop or Claude Code
- **Proving test:** `make demo` exits 0 without key; `@cli` test for two writers via Bolt;
  MCP server starts and lists its tools.
- **Added ACs (owner, 2026-12-05, after the WP7a merge):**
  - `run_cypher` is provably read-only: it always runs on a `read_only=True` connection (the
    planner agent and MCP server get a read-only GraphWorker), and a test shows that `CREATE`,
    `MERGE`, `SET`, `DELETE` and `DETACH DELETE` statements each fail with a clear error and
    leave the store unchanged (node/relationship counts and a property checksum before = after).
  - WP7a re-review notes: the `timeout_s` clamp has a test (a value above the setting runs with
    the setting); `row_cap` / `timeout_s` <= 0 are rejected with a clear error.
- **Scope change (owner, 2026-12-07: no API key, none will be bought):**
  1. `make demo` uses no LLM: it runs the Cypher-only explainer, FVA and the cold-start forecast
     through the planner tools and prints the answers. No replay recordings; no recording command.
  2. The planner agent's default provider is an OpenAI-compatible local endpoint (Ollama, `qwen3:8b`, fallback
     `qwen3.5:latest`, thinking off, `make agent-smoke` outside `make check`; configured in settings.toml); Anthropic/OpenAI are optional providers via `.env`
     for judges with keys. Tests use the stubbed model; nothing in `make check` needs a model or the
     network.
  3. `forecasttrail-mcp` is the primary "AI agent" path: README documents
     `claude mcp add forecasttrail -- uv run forecasttrail-mcp` (Claude Code) plus a Claude Desktop
     config snippet. The video uses Claude Code as the MCP client.
  4. E3b with the local model only if time allows after the must-haves; E3c dropped.
  5. The explain tool is switched to `explain/change_lineage` only if WP5.3 passes (separate commit).
- **Added ACs (owner, 2026-12-07):**
  - Discovery tool `list_scope` (planner tool + MCP tool + CLI command): forecast SKUs with
    descriptions, cycles, horizons, launch products (validation/test), planners (simulated), so
    agents find valid inputs without reading docs.
  - CLI commands with arguments mirroring the planner tools (same tool functions), e.g.
    `ft explain --sku 21916 --week 2011-W40 --from 2011-W36 --to 2011-W37`, `ft history --sku ...`,
    `ft fva --by planner`, `ft analogs --sku ... --mode day0`.
  - Out-of-scope inputs (unknown SKU, SKU not in the forecast set, unknown cycle) return a clear
    message naming the valid scope and pointing to `list_scope`, never an empty result; a test for
    each case.

### WP5.3: Week-level lineage (ADR-0022) and explanation evidence
- **Owner:** forecasting-scientist · **Branch:** wp5-lineage (worktree `../ft-wp5-lineage`) ·
  time box: reviewed by Tue 8 Dec 12:00 Europe/Madrid, else revert and report as future work.
- **Contract:** ADR-0022 (pre-registered, committed alone before code): ALTERS edges by diff,
  driver read windows derived in Cypher, candidate rule with fixed epsilon, two-arm E3a.
- **Explanation evidence (owner, 2026-12-07):** for each named change, explain output shows its
  counterfactual effect on that forecast, precomputed at build time and stored on the graph
  (e.g. `(Change)-[:MOVED {effect}]->(Forecast)`) so explain stays fast. Done in WP5.3 if lineage
  passes with time left inside the time box, otherwise right after WP7b; the choice is recorded
  here and in docs/progress.md. If WP5.3 succeeds, both explainer versions stay callable
  (v1 source-level `explain/change`, v2 week-level `explain/change_lineage`) so the demo can show
  v1 vs v2 on the same question.
- **Explanation evidence done (2026-12-07, after WP7b, worktree `../ft-moved`):** ADR-0023,
  `(Change)-[:MOVED {effect}]->(Forecast)` written by the simulation step with E3a's
  counterfactual (ADR-0020); both explainers return it in their `changes` items.
- **Default at merge (owner, 2026-12-07):** if WP5.3 passes its criteria (S1, S2), the explain
  default switches to v2 at its merge (agent tool, MCP, `ft explain`, `make demo`); v1 stays
  available for the comparison. If it fails, v1 stays the default and the README does not
  mention the v2 option.
- **Outcome (2026-12-07):** S1 (data_revision) and S2 FAILED as pre-registered; v1 stays the
  default, v2 callable for the comparison only, not in the README. Explanation evidence (MOVED) is
  done right after WP7b (lineage failed).
- **Added ACs (owner, 2026-12-07):** E3a never opens its source store writable (decoys only in the
  scratch copy); a test runs the full non-LLM eval on a built store and asserts the build
  fingerprint stays VALID. It takes > 2 min, so it is `@pytest.mark.slow`: `make check` excludes
  slow tests and `make check-full` (check + slow) is a required step before every merge into main
  and before `ft export`.

### WP8: Export, viewer, LLM evals
- **Owners:** graph-engineer (export, viewer) + agent-engineer (E3b, optional) · **Branch:** main
- **Outputs:** `stores/forecasttrail.rl` (< 50 MB, counts match); `viewer/`; E3b (local model) in
  the report only if time allows (E3c dropped);
  `store`-marked tests enabled in CI.
- **AC:** Viewer opens the committed store (or JSON fallback); E3 table has E3a (E3b if run)
- **Proving test:** `pytest -m store` against the `.rl`; size check; viewer smoke test.
- **Store-size decision (owner, 2026-12-05):** the committed `.rl` keeps `Product.desc_emb` so it
  is self-contained (MCP and the viewer can run analog search on it). Re-measure after the WP3
  and WP6 merges (41.3 MB after WP2, embeddings ~31 MB of it). If it exceeds 47 MB, fallback: PCA
  to 128 dims, fitted only on products launched before the validation window, accepted only if
  every validation E4 metric changes by less than 2% (relative); otherwise stop and ask. The PCA
  fit window, dims and threshold go in settings.toml; the vector index dims follow.
- **Lean export and clean-build rule (owner, 2026-12-07; ADR-0019):** the committed `.rl` keeps
  only properties read by `queries/*.cypher`, the agent tools and the viewer JSON; the working
  store keeps everything (`make build` produces the full store). Dropped (`[export]
  drop_properties`, audited by `ft audit-properties`, enforced by `ft export`): BOUGHT.qty,
  BOUGHT.n_orders, SOLD.revenue, SOLD.price, Customer.country, Theme.keywords. Contracts must not
  read them. Lean export 43.8 MB (46.2 MB before), PCA trigger 47 MB: PCA stays the fallback only
  if the lean export is still above 47 MB after WP5 and WP7b. The committed `.rl` is always
  produced from a clean full `ft build` (fingerprint `<store>.build.json`), never from a store
  the two-writer demo or agent runs wrote to; `ft export` refuses otherwise and checks size
  limits before replacing the file (exit 2 over the PCA trigger).
- **Viewer (2026-12-07):** JSON export + Cytoscape (relate-wasm 1.5.0 cannot open a `.rl`);
  Cytoscape 3.30.2 vendored in `viewer/vendor/` (MIT, sha256 83e8c54a…ac81), works offline.
  Default demo SKU 22139, target 2011-W40: shot (a) cycles 2011-W36 → 2011-W37, the simulated
  data revision explains the change and its counterfactual effect is shown alongside; shot (b)
  cycle 2011-W38, simulated christmas_booster override (+20%, FVA −15.1), planner labeled
  simulated on screen. Overrides from another cycle are labeled with their cycle. Recheck both
  shots after WP5.3 merges or is reverted.
- **WP8 part 2 (owner, 2026-12-07):** generate a viewer screenshot/GIF of SKU 22139's explanation
  path for the README top.
  Done 2026-12-08 (branch wp8-final): `make viewer-gif` (`forecasttrail.viewer_shots`, settings
  `[viewer.shots]`) drives the viewer in headless Chromium (playwright dev dependency; `make
  browser` downloads the headless shell to ~/.cache, no sudo), checks the page text against the
  settings and writes `docs/img/viewer_22139_a.png` (shot a: the SIMULATED data revision and its MOVED effect), `_b.png` (shot b: the SIMULATED override of cycle 2011-W38) and `.gif`.
  Both shots verified on JSON exported read-only from the rebuilt store (with MOVED). Browser
  tests are marked `browser` (excluded from `make check` and CI; `make test-browser`).

### WP9: README, video script, Devpost
- **Owner:** orchestrator (me), reviewer checks every number traces to `eval/report.md`.
- **AC:** A fresh clone on a clean machine reaches `make demo` output in < 10 min following only
  the README
- **README top (owner, 2026-12-07), in this order:** one-line pitch; the viewer screenshot/GIF of
  SKU 22139's path (from WP8 part 2); three commands; a 4-sentence "30-second tour" using numbers
  from `eval/report.md`; then the template sections and the results table, including the
  negative results.
- **README content decided by the owner (2026-12-07); every number from `eval/report.md`:**
  - E1, E2, FVA exactly as measured; no claim that the model beats simple baselines or that the
    graph improves accuracy. "By construction" labels for the model-change detection and the
    informed planner's FVA.
  - Cold start: (1) "vector search plus a launch-price penalty beats vector-only search (CI
    excludes 0); the theme (graph) bonus got zero weight in validation tuning." (2) Week 1:
    analogs rescaled to the observed first week beat both baselines on 8-week total error (both
    CIs exclude 0); weekly-curve WAPE is a tie; the customer-graph signal got zero weight in
    validation tuning. (3) Weeks 2–8 WAPE day 0 → week 1 (from the report). State plainly that
    absolute WAPE is high because cold start is hard and the baselines are no better.
  - "We tested three graph-derived accuracy signals: theme momentum (E2), shared themes for
    analogs, early-customer overlap. None improved accuracy on this data. The graph's role here
    is explanation, lineage and override evaluation (E3, FVA), and leakage-safe retrieval."
  - The committed store is lean (list the 6 dropped properties); `make build` produces the full
    store.
  - Day-0 sensitivity (from `eval/report.md` E4, pre-committed in ADR-0005): forcing the theme
    (graph) bonus on at the smallest nonzero grid weight changes nothing measurable against the
    tuned method (both CIs include 0) and still beats vector-only search because the price penalty
    stays; the method is unchanged.
  - Development notes (owner, 2026-12-08): `make viewer-gif` needs a headless Chromium once:
    `uv run playwright install chromium` (`make browser` installs the smaller headless shell).
    playwright is a dev dependency; users of `make demo` and the MCP server don't need it.
  - Rules §4 statement: the planner agent's default provider is a local OpenAI-compatible model
    (Ollama, `qwen3:8b`, fallback `qwen3.5:latest`); judges with keys can pick Anthropic or OpenAI and enter the key in
    `.env` (see `.env.example`); `make demo` needs no key and no LLM. The primary AI-agent path is
    `forecasttrail-mcp` with Claude Code (`claude mcp add forecasttrail -- uv run forecasttrail-mcp`)
    or Claude Desktop (config snippet).
  - The tools work with any MCP client, not only Claude.
  - Safety line: `run_cypher` is read-only (read-only connection, write clauses rejected, row cap
    and timeout), proven by tests for CREATE, MERGE, SET, DELETE and DETACH DELETE.
- **Stretch after WP7b:** split-conformal scaling of p10/p90 fitted on validation launches only,
  coverage reported on test launches.
- **GitHub Pages (owner, 2026-12-08):** `.github/workflows/pages.yml` publishes `viewer/` as a
  static site (committed JSON, vendored Cytoscape, no external requests; test
  `tests/test_viewer_static.py`). Manual trigger only. One-time step AFTER the repo is public:
  Settings -> Pages -> Source: "GitHub Actions", then Actions -> Pages -> Run workflow. Live link
  https://mansilla13.github.io/forecasttrail/ is in the README top and docs/devpost.md (404 until
  enabled). Re-run the workflow after any viewer/ change.
- **WP9 checklist, LAST step before the repo goes public (owner, 2026-12-07; timing 2026-12-08):**
  only after the last builder and worktree are done (worktrees need them tracked): untrack
  `CLAUDE.md` and `.claude/` (`git rm --cached`, add both to `.gitignore`, keep them locally),
  untrack only, history kept as it is; replace their role in the docs with neutral wording.
- **Proving test:** fresh-clone run timed; a script that checks every number in the README Results section appears in
  `eval/report.md`.

## 3. Contracts frozen at the seam (columns)

| Query | Params | Returns |
| --- | --- | --- |
| `explain/history` | sku, week | cycle, value, p10, p90 |
| `explain/change` | sku, week, c1, c2 | driver, factor, source, changes (list of {description, effect, effect_cycle, joint_with}, ADR-0023), overrides |
| `explain/change_lineage` (ADR-0022; week-level lineage, E3a second arm) | sku, week, c1, c2, eps | driver, factor, source, changes (list of {description, effect, effect_cycle, joint_with}, ADR-0023), overrides |
| `explain/driver_reads` (ADR-0022) | none | name, read_anchor, read_from, read_to |
| `fva/by_planner` | none | planner, reason, n, mae_model, mae_final, fva |
| `analog/day0` | new, launch, w_theme, w_price, k | sku, description, sim, shared_themes, price_dist, score |
| `analog/week1` | new, launch, launch_week, k | sku, description, shared_customers, p_customers, overlap, cosine |
| `analog/eligible` | launch | sku, first_sale, curve_complete, launch_price, themes |
| `analog/products` | skus | sku, first_sale, curve_complete, launch_price, themes |
| `analog/curves` | skus | sku, first_sale, week_iso, week_start, qty |
| `analog/cold_start_counts` | none | forecasts, based_on, in_cycle, bad_identity |
| `load/analog/cold_start_forecasts` (write) | rows: id, sku, cycle, target_week, horizon, value, p10, p90 | none |
| `load/analog/based_on` (write) | rows: id, analog, weight, method, rank | none |
| `features/theme_momentum` | skus, from, as_of, weeks | sku, theme_momentum |
| `forecast/additivity` | none | id, cycle, value, base_value, shap_sum, n_drivers |
| `forecast/in_cycle_counts` | none | id, n_in_cycle |
| `forecast/cycle_summary` | none | cycle, as_of, model_version, base_value, forecasts, revises |
| `forecast/clear_stale_driven_by` (write) | rows: id, drivers | none |
| `load/{sources,drivers,cycles,forecasts,driven_by,revises}` (write) | rows | none |
| `load/{changes,change_affects,planners,overrides}` (write) | rows | none |
| `load/drivers` (write) | rows: name, sources, read_anchor, read_from, read_to (ADR-0022) | none |
| `load/change_alters` (write; ADR-0022) | rows: id, week, delta | none |
| `sim/change_alters` (ADR-0022) | none | id, kind, sku, week, delta |
| `load/moved` (write; ADR-0023) | rows: id, forecast, effect | none |
| `sim/moved` (ADR-0023) | none | id, kind, forecast, sku, cycle, target_week, effect |
| `sim/clear_changes`, `sim/clear_overrides` (write) | none | none |
| `sim/statistical_forecasts` | none | id, sku, cycle, target_week, horizon, value, actual (SOLD qty of the target week, 0 when missing) |
| `sim/theme_skus` | theme, skus | sku |
| `sim/changes` | none | id, kind, cycle, sku, magnitude, description, injected, sources, affects |
| `sim/overrides` | none | id, delta_pct, reason, cycle, simulated, planners, forecasts |
| `sim/planners` | none | name, persona, simulated, overrides |
| `eval/decoy_changes` (write; scratch store only, ADR-0020) | rows: id, kind, cycle, sku, magnitude, description, source | none |
| `eval/decoy_count` | none | n |
| `eval/pair_driver_deltas` (ADR-0022, read-week decoy sampling) | c1, c2 | sku, week, driver, delta |
| `agent/list_cycles` | none | cycle, as_of, model_version |
| `agent/product` | sku | sku, description, first_sale, launch_price, is_launch |
| `agent/analogs_by_text` | emb, dims, launch, themes, w_theme, k | sku, description, sim, shared_themes, score |
| `agent/cold_start` | sku | cycle, target_week, horizon, value, p10, p90, analogs (list of {sku, description, weight, method, rank}) |
| `agent/latest_forecasts` | planner | cycle, sku, target_week, horizon, value, p10, p90, override_delta_pct |
| `agent/planner` | planner | planner, persona |
| `agent/record_override` (write) | sku, target_week, planner, delta_pct, reason | override_id, forecast_id, cycle, value, adjusted_value |
| `agent/scope_summary` | none | cycles, first_cycle, last_cycle, skus, first_week, last_week, horizons |
| `agent/scope_skus` | offset, limit | total, skus (list of {sku, description}) |
| `agent/scope_launches` | from, to, offset, limit | total, launches (list of {sku, description, first_sale, cold_start}) |
| `agent/sku_scope` | sku | known, description, statistical, cold_start |
| `agent/check_forecast_ids` | none | forecasts, ids |
| `agent/check_in_cycle` | none | bad |
| `agent/check_cold_start` | none | forecasts, bad |
| `agent/check_overrides` | none | overrides, bad |
| `agent/check_cycle` | cycle | forecasts, revises, bad |
| `agent/writers_progress` (write, two-writer test) | run | commits |
| `export/demo_candidates` | limit | sku, week, c1, c2, delta, changes, overrides |
| `export/path_forecasts` | sku, week | id, cycle, horizon, value, p10, p90, revises, delta, model_version |
| `export/path_drivers` | sku, week | forecast, driver, rank, shap, feature_value, sources |
| `export/path_changes` | sku, c1, c2 | id, kind, cycle, magnitude, description, injected, sources |
| `export/path_overrides` | sku, week | id, forecast, cycle, delta_pct, reason, simulated, planner, persona, planner_simulated |
| `export/actuals` | sku, week_ids | week, qty |
| `export/cold_start_candidates` | limit | sku, description, launch_week, weeks, total, analogs |
| `export/drop_node_property`, `export/drop_rel_property` (write, export scratch copy only) | owner, key | none |

New queries add a row here in the same commit.

Week ids (amended 2026-12-05, from track C): every week id (`BOUGHT.first_week`, `Cycle` ids,
`Forecast.cycle`/`target_week`, and the `analog/week1` param `$launch_week`;
`$launch_week_plus_1` was dropped 2026-12-05, owner) is a zero-padded ISO week-year string such as `"2011-W05"`, never an int.
Queries compare week ids as strings; that is valid only because string order equals date order
for this format (tested in track B, `tests/test_week_ids.py`). `analog/week1` returns
`description` (agent tools need it).

`Forecast` node contract (confirmed 2026-12-04; `IN_CYCLE` rule pending owner confirmation): statistical forecasts have exactly one `IN_CYCLE`, cold-start forecasts none (`FOR` + `TARGETS` + `BASED_ON`); statistical `target_week` = cycle week + horizon; `Cycle.as_of` = Sunday before the cycle week; `Override.delta_pct` is a fraction (0.2 = +20%); `OTHER` driver has no `COMPUTED_FROM` (WP5 decides how `model_bump` is explained). `id` = `sku:cycle:target_week`; `sku`, `cycle`,
`target_week`, `horizon` (1–4 statistical; weeks since launch 1–8 cold-start), `kind`
(`statistical` | `cold_start`), `value` (units), `p10`, `p90`. Cold-start `cycle` = launch week ISO
id. `DRIVEN_BY.shap` on the log scale; SHAP base value on `Cycle.base_value`.
Analog queries keep `$k` from settings.toml (the doc's fixed LIMIT 10/20 were shorthand).

## 4. Parallel mechanics (awaiting approval)

- One git worktree and branch per track: `../ft-track-a`, `../ft-track-b`, `../ft-track-c`
  on branches `track-a`, `track-b`, `track-c`, all from main after the seam commit.
- **Stores:** each track writes only to `stores/tmp/<track>/` inside its own worktree (git-ignored),
  seeded by copying the closed base store built in WP2. Only WP7b and later write
  `stores/planning/` on main. No two processes ever open the same store for writing.
- **Raw data:** `data/raw/` is git-ignored, so worktrees do not get it. It is shared read-only by
  setting `paths.raw_dir` via an absolute override (env var added in the seam) pointing to the main
  checkout. `data/processed/` is committed before branching, so every worktree has it.
- Each worktree runs `uv sync` once (own `.venv`).
- **Merge rule:** reviewer PASS on the branch → rebase on main → `make check` green on the branch →
  merge to main → `make check` green on main → commit. Merge order: C, B, A (smallest blast radius
  first; A carries the most schema writes).
- Within a track, one subagent run per WP. Tracks run concurrently as background agents.

## 5. Schedule (design doc target: must-haves WP0–WP7 done by Tue 8 Dec)

| Day | Main | Track A | Track B | Track C |
| --- | --- | --- | --- | --- |
| Fri 4 | WP0 commit, WP1 (+ review) | | | |
| Sat 5 | WP2 (+ review), SEAM; branch tracks | WP3 starts | WP6 starts | WP7a |
| Sun 6 | merge C | WP3 → WP4 | WP6 | WP7a review/merge |
| Mon 7 | merge B | WP5 (queries, E1, E2, E3a, FVA) | WP6 review/merge | |
| Tue 8 | merge A; WP7b (planner, override agent, replay, two writers, MCP) | | | |
| Wed 9 | WP8 (export, viewer; E3b with the local model if time allows) | | | |
| Thu 10 | WP9, fresh-clone test, **submit** | | | |

Design doc days for comparison: WP1+WP2 Fri 4, WP3+WP4 Sat 5, WP5 Sun 6, WP6 Mon 7, WP7 Tue 8,
WP8 Wed 9, WP9 Wed–Thu. We are about half a day behind on WP2; the parallel tracks absorb it.
Stretch items dropped in this order if late (design doc): E3(c) log baseline, WASM viewer (keep
JSON fallback), quantile models (keep point forecasts), live-follow terminal in the video.

## 6. Leftover WP0 risk checks (design doc "Open risks", not yet run)

| Risk | Status | Where it gets checked |
| --- | --- | --- |
| CLI install | done: `relate --version` = v1.5.0 | — |
| Two Bolt writers through `relate serve` | done 2026-12-04: PASS (no lost or duplicate commits); needs >= 10 retries under contention, see progress.md | WP7a turns the spike into the `@cli` invariant test |
| WASM opening a committed `.rl` from a URL | open | Track C spike, small; result decides WP8 viewer path |
| Store size | open | WP2 (measure `SOLD`/`BOUGHT`), again at WP8 |
| Explain query speed | open | WP5 `PROFILE` |
