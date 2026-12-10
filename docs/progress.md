# Progress log

Live log: newest entries at the bottom. Full history up to WP1.1 (decisions, measurements, review
findings) is in `docs/progress-archive.md`; open it only when a brief points you there.

## State at 2026-12-04 (Fri), end of day

| WP | Status | Commit |
| --- | --- | --- |
| WP0 scaffold | done | 9012cdd |
| WP1 ingest | done, reviewed (fail → fix → pass) | 2558959 |
| WP1.1 rule 7, launch price, curve_complete; retry policy; ADR-0005 | done, reviewed (pass) | 6dc1264 |
| WP2 base graph + embeddings | done, reviewed (pass) | see git log |
| WP3 cycles, LightGBM, SHAP (track A) | done, reviewed (fail on base flake → fix → pass), merged 7 Dec | see git log |
| WP4 simulation, four planners (track A) | done, reviewed (pass; fix round re-reviewed pass), merged 7 Dec | see git log |
| WP6 analogs, cold start, E4 (track B) | done, reviewed (fail → fix → pass; fix round re-reviewed pass), merged 7 Dec | see git log |
| WP8 part 1 export, lean store, viewer (track D) | done, reviewed (pass), merged 7 Dec | see git log |
| WP5 explain/FVA queries, E1, E2, E3a, FVA | done, reviewed (fail → R2 fail → R3 pass), merged 7 Dec | 46bdb5a |
| E4 docs round (ADR-0005 decomposition, negative finding, themes-forced-on sensitivity) | done, reviewed (pass), merged 7 Dec | ef45a09 |
| WP5.3 week-level lineage (ADR-0022) | done; criteria S1/S2 FAILED as pre-registered; reviewed (pass), merged 7 Dec, v1 stays default | 9ae4a44 |
| WP7b agent integration (no-LLM demo, local model, MCP, list_scope, tool CLI) | done, reviewed (pass), merged 8 Dec | e29f114 |
| E4 follow-ups (gated gain sentence, sensitivity tests) | done, reviewed (pass), merged 8 Dec | 857c379 |
| Explanation evidence (MOVED effect edges, ADR-0023; v2 callable) | done, reviewed (fail → fix → pass), merged 8 Dec | c27a0a1 |
| WP7a agent groundwork (track C) | done, reviewed (fail → fix → pass), merged 5 Dec | e47db52 |

`make check`: 133 passed (after WP2). Relate CLI v1.5.0 on PATH; two-writer `relate serve` risk check PASS.

## Facts WP2 needs (from the archive)

- Processed data: 4,707 products, 5,852 customers, 106 weeks (2009-W49..2011-W49), 196,144
  SKU-weeks with sales (load `SOLD` only where qty > 0; `weekly_sales` is a dense grid),
  480,971 customer-product pairs (`BOUGHT`; `qty`/`n_orders` are whole-period totals, never used
  for launch analogs). Forecast set 300, launch set 1,164 (526 validation / 491 test / 147 none).
- Dates in parquet are midnight timestamps: load them as Cypher `DATE` (plan WP2, review finding).
- Vector index `product_desc` filters on `first_sale`, `launch_price`, `curve_complete`.

## Open items

- WP3: test that the ingest pipeline passes the pre-cycle cutoff (leakage rule L-d).
- WP6: `analog/week1.cypher` to rules L-a/L-b; `analog/__init__.py` docstring still says
  `first_sale < launch`.
- WP7: wire `Secrets.ft_bolt_token` to `relate serve --auth` (Makefile `serve` passes none).
- `ingest/raw.py` download timeout (120 s) hard-coded; move to `[data]` when next touched.
- WP6 (optional): theme keyword false positives (~50 of 6,338: EGG CUP→EASTER, TEA TOWEL→TEA,
  LIGHT PINK→LIGHT, STAR WARS→STAR); a stop-phrase list if the theme bonus matters in tuning.
- Store size: decided 5 Dec (owner), see plan WP8: embeddings stay in the committed `.rl`;
  re-measure after the WP3 and WP6 merges; PCA-128 fallback only above 47 MB.
- Vector score scale (owner-verified 5 Dec): Relate's cosine SEARCH score is (1 + cos) / 2;
  unrelated products score 0.5. Analog weights use 2*score − 1 clipped at 0 (sent to WP6).
- Open risks: WASM viewer, store size (test `.rl` 41.3 MB after WP2, dominated by JSON-encoded
  `desc_emb`; see WP2 entry), explain query speed (WP5).

## WP2: base graph and embeddings (2026-12-04)

Done: `ft build --step base [--store PATH] [--force]` (`make build`, `FORCE=1` to rebuild) builds
the store from scratch: schema, Product (+ `desc_emb`), Theme, HAS_THEME, Week, Customer, SOLD,
BOUGHT. Code: `graph/build.py` (pure row builders + batched writer), `graph/checks.py` (reusable
DATE check), `analog.embed_descriptions` (fastembed), 8 load queries in `queries/load/`, 3 new
meta queries, `queries/golden/base_counts.json`, `config/themes.toml`.

**Measurements** (real run into `stores/planning/`, 32 cores, model already cached):

| Step | Rows | Seconds |
| --- | --- | --- |
| products | 4,707 | 0.2 |
| embeddings (fastembed bge-small, 384-d) | 4,707 | 6.0 (19.6 on the first run incl. 12 s model download) |
| themes / has_theme | 42 / 6,338 | 0.1 |
| weeks / customers | 106 / 5,852 | 0.1 |
| sold | 196,144 | 5.5 |
| bought | 480,971 | 17.7 |
| total `make build FORCE=1` (wall) | | 32.9 (46.8 first run) |

Counts (store = parquet = golden): Product 4,707, Customer 5,852, Week 106, Theme 42; SOLD
196,144, BOUGHT 480,971, HAS_THEME 6,338. Theme coverage 82.3% of products have >= 1 theme.
Retries: 0 (gave up 0). Directory store 39 MB.

**Test `.rl`** (`relate clone stores/planning stores/tmp/wp2-test.rl`): **41.3 MB**: under the
50 MB limit, over the 25 MB target. Relationships are not what dominates: the snapshot's node
parquet is 31.3 MB, of which 31.1 MB is Relate's JSON `properties` column, where each 384-d
`desc_emb` is stored as JSON (`{"t":"float","v":...}` per element, ~6.6 KB per product).
Relationship parquet is 9.4 MB in total. Ablations (same build, cloned): without BOUGHT 34.8 MB,
without SOLD 38.6 MB, without both 32.0 MB. The design doc's fallback (BOUGHT only for launches
and candidate analogs, SOLD only for in-scope products) would save at most ~9 MB and cannot reach
25 MB. Not trimmed (orchestrator's call). Options if needed: drop `desc_emb` from the committed
`.rl` and recompute at load (embeddings take 6 s), or check whether another
`--to-snapshot-format` stores vectors natively. Each further WP adds nodes (Forecast ~15k).

**5-SKU day-0 spot check** (test-split launches, `analog/day0`, `$launch` = first_sale as
`datetime.date`, k = 10, top 5 shown, real fastembed vectors). All five return 10 analogs:

#### 23292 SPACEBOY CHILDRENS CUP | launch_price 1.05 | first_sale 2011-06-13 | 10 analogs (k=10)
| # | sku | description | launch_price | sim | shared_themes | score |
|---|---|---|---|---|---|---|
| 1 | 22975 | SPACEBOY CHILDRENS EGG CUP | 1.25 | 0.965 | 2 | 1.047 |
| 2 | 22972 | CHILDREN'S SPACEBOY MUG | 1.65 | 0.950 | 2 | 1.005 |
| 3 | 22976 | CIRCUS PARADE CHILDRENS EGG CUP | 1.25 | 0.885 | 2 | 0.967 |
| 4 | 22977 | DOLLY GIRL CHILDRENS EGG CUP | 1.25 | 0.869 | 2 | 0.952 |
| 5 | 22974 | CHILDRENS DOLLY GIRL MUG | 1.65 | 0.860 | 2 | 0.914 |

#### 23344 JUMBO BAG 50'S CHRISTMAS | launch_price 2.08 | first_sale 2011-06-15 | 10 analogs (k=10)
| # | sku | description | launch_price | sim | shared_themes | score |
|---|---|---|---|---|---|---|
| 1 | 20711 | JUMBO BAG TOYS | 1.65 | 0.912 | 1 | 0.939 |
| 2 | 22086 | PAPER CHAIN KIT 50'S CHRISTMAS | 2.55 | 0.905 | 1 | 0.934 |
| 3 | 85099F | JUMBO BAG STRAWBERRY | 1.65 | 0.891 | 1 | 0.918 |
| 4 | 21929 | JUMBO BAG PINK VINTAGE PAISLEY | 1.95 | 0.872 | 1 | 0.916 |
| 5 | 22663 | JUMBO BAG DOLLY GIRL DESIGN | 1.95 | 0.870 | 1 | 0.913 |

#### 23173 REGENCY TEAPOT ROSES | launch_price 8.15 | first_sale 2011-05-10 | 10 analogs (k=10)
| # | sku | description | launch_price | sim | shared_themes | score |
|---|---|---|---|---|---|---|
| 1 | 22699 | ROSES REGENCY TEACUP AND SAUCER | 2.40 | 0.944 | 3 | 0.972 |
| 2 | 37484 | ENGLISH ROSE TEA FOR ONE GIFT BOX | 6.75 | 0.883 | 2 | 0.964 |
| 3 | 47504J | ENGLISH ROSE SET/3 GARDEN TOOLS | 7.95 | 0.886 | 1 | 0.934 |
| 4 | 84680 | CLASSICAL ROSE URN | 7.95 | 0.877 | 1 | 0.924 |
| 5 | 21527 | RED RETROSPOT TRADITIONAL TEAPOT | 7.95 | 0.864 | 1 | 0.911 |

#### 23069 EDWARDIAN PHOTO FRAME | launch_price 6.25 | first_sale 2011-04-26 | 10 analogs (k=10)
| # | sku | description | launch_price | sim | shared_themes | score |
|---|---|---|---|---|---|---|
| 1 | 85167A | WHITE GRAND BAROQUE PHOTO FRAME | 4.25 | 0.887 | 2 | 0.949 |
| 2 | 84705A | ENGLISH ROSE PHOTO FRAME | 4.65 | 0.912 | 1 | 0.933 |
| 3 | 85167B | BLACK GRAND BAROQUE PHOTO FRAME | 3.39 | 0.882 | 2 | 0.921 |
| 4 | 22170 | PICTURE FRAME WOOD TRIPLE PORTRAIT | 6.75 | 0.867 | 1 | 0.910 |
| 5 | 84608 | ORNATE EDWARDIAN CANDLE HOLDER | 7.95 | 0.883 | 1 | 0.909 |

#### 23130 MISTLETOE HEART WREATH GREEN | launch_price 4.15 | first_sale 2011-05-01 | 10 analogs (k=10)
| # | sku | description | launch_price | sim | shared_themes | score |
|---|---|---|---|---|---|---|
| 1 | 21350 | GINGHAM HEART WREATH | 2.95 | 0.899 | 2 | 0.964 |
| 2 | 21349 | IVY HEART WREATH | 6.75 | 0.901 | 2 | 0.952 |
| 3 | 22318 | FIVE HEART HANGING DECORATION | 2.95 | 0.875 | 2 | 0.941 |
| 4 | 21008 | ETCHED GLASS HEART TREE DECORATION | 2.51 | 0.872 | 2 | 0.922 |
| 5 | 47574B | ENGLISH ROSE SCENTED HANGING HEART | 4.25 | 0.874 | 1 | 0.922 |

Analogs look sensible: same product family (cups/mugs, jumbo bags, rose tea ware, photo frames,
heart wreaths), launch prices close, and themes add a small re-ranking bonus.

**Tests** (`tests/test_load.py`, 32 tests; store-level ones run on a fixture store built from a
150-SKU parquet slice with hashed vectors, always, and on the built store, skipped when absent):
counts vs parquet and golden; every temporal property is DATE (discovers all node and
relationship properties via `valueType()`; plus a negative test with a LOCAL DATETIME); every
Product has first_sale, curve_complete (= first_sale + 8 weeks), price_band, desc_emb,
launch_price > 0; is_launch = launch set; no BOUGHT without first_week (L-a); SOLD only qty > 0;
day0 returns analogs for 5 real test launches, all with curve_complete <= launch; loading twice
leaves counts unchanged; a retryable error per load query is retried and counted; load queries
use MERGE, never CREATE; `--force` wipes only stores/planning or inside stores/tmp. Query compile
test covers the new queries (PARAMS gained `rows`, `dims`). `make check`: 133 passed.

**Decisions not in the design doc**

- `BOUGHT.first_week` stays a string ISO week id (`2010-W09`, as in the parquet; sorts
  chronologically), not a date. WP6 compares it with the launch week's ISO id.
- `Customer.id` stays a string (as in the parquet), not an integer.
- Themes: 42 curated themes in `config/themes.toml` (`paths.themes_file`), each a list of
  whole-word keywords incl. plurals/synonyms (e.g. SPOTS = RETROSPOT, POLKADOT, ...); words are
  `[A-Z0-9]+` runs, so `T-LIGHT` matches LIGHT. `Theme.keywords` is stored on the node.
- Embeddings embed the raw upper-case description (bge tokenizer is uncased).
- New config: `[build] batch_size = 5000`, `embed_batch_size = 256`; `paths.themes_file`,
  `paths.tmp_stores`, `paths.fastembed_cache`.
- `ft build` refuses a non-empty target; `--force` deletes only `working_store` (or inside it) or
  a store strictly inside `stores/tmp`. `make build` no longer depends on `init-store`.
- Tests use hashed bag-of-words vectors (16-d) in the fixture store, so CI needs no model download.
- `graph.checks.DATE_PROPERTIES` lists the doc's date properties; later WPs add theirs there.
- Schema unchanged.

## SEAM: integration seams (2026-12-04)

Done (orchestrator step before tracks A/B/C branch):
- **Registries** (`src/forecasttrail/steps.py`): `BUILD_STEPS` (base → cycles → simulation →
  analogs) and `EXPERIMENTS` (e1, e2, e3a, fva, e4; e3b/e3c `llm`). Each slot names its module;
  a track creates that module and decorates one function (`@build_step("cycles")` in
  `forecast/step.py`, `@experiment("e4")` in `experiments/e4.py`). No track edits cli.py, the
  Makefile or steps.py. `ft build` (no `--step`) runs every implemented step in declared order
  and lists the unimplemented ones; `--step` is repeatable; unknown or unimplemented names are
  clear errors; `--force` only with the base step; later steps need an existing store.
  `ft eval [NAMES]` writes `eval/results/<name>.csv` and a stub `eval/report.md` (lists results).
  The base step moved from cli.py to `graph/base_step.py`. `make build` = `ft build`
  (`STEP=`, `FORCE=1`).
- **Overrides** (ADR-0006): `FT_STORE`, `FT_RAW_DIR` in `config.get_config()`; relative paths
  resolve against the repo root; `--store` wins.
- **Safety** (WP2 review): `--force` also refuses targets outside the repo root, the root, `stores/`
  and ancestors of `committed_store`. `graph/build.py` reads file names from
  `ingest.pipeline.output_paths` (`BASE_TABLES`, `base_paths`).
- **Fixture graph** (`tests/fixtures/trail.py`, pytest fixture `fixture_graph`,
  `uv run python -m tests.fixtures.trail <path>` writes a store): 3 products (1 launch with 2
  cold-start forecasts BASED_ON 2 analogs), weeks 2011-W27..W35 with SOLD, 2 customers/BOUGHT,
  2 themes, Cycles 2011-W30/W31 with base_value, 16 statistical forecasts (h 1–4) with FOR,
  IN_CYCLE, TARGETS, 6 REVISES, DRIVEN_BY top 5 + OTHER (base_value + Σshap = log(value) exactly),
  7 Drivers COMPUTED_FROM 5 Sources, 2 injected Changes (IN_SOURCE, AFFECTS), 2 Planners, 3
  Overrides. Business layer loaded with `queries/load/*`, the rest with new MERGE queries in
  `queries/fixture/` (10 files, test-only; Track A/B write their own `queries/load/` files).
  `explain/history`, `explain/change`, `fva/by_planner` (drafts) return their §3 columns,
  non-empty, on it (`tests/test_fixture_graph.py`).
- **Proving run**: `ft build --store stores/tmp/x --step base` 34 s wall, counts = parquet.
- **Size spike** (`relate clone --to-snapshot-format`, source stores/planning 39 MB dir):
  parquet (default) 41.3 MB, json 123.3 MB, markdown fails (Product key collision on duplicate
  descriptions: markdown vault names files by a non-unique property). No codec stores vectors
  natively: raw float32 `desc_emb` would be 7.2 MB, it costs ~31 MB in parquet (JSON per
  element). Copy with `desc_emb` removed: 10.1 MB (.rl, parquet). Temporary files deleted.

Conventions the fixture fixed (WP3/WP6 to confirm or change, tests will tell): statistical
`target_week = cycle + horizon` weeks; `Cycle.as_of` = Sunday before the cycle week; cold-start
horizon 1 = launch week; `Override.delta_pct` is a fraction (0.2 = +20%, as `fva/by_planner`
assumes); `OTHER` has no COMPUTED_FROM; `DRIVEN_BY.rank` 1–5, OTHER rank 6, OTHER
`feature_value` null.

**SEAM review fixes** (review FAIL → fixed):
- Registry tests never register on the global `BUILD_STEPS`/`EXPERIMENTS`: they monkeypatch
  `forecasttrail.cli`'s registries with throwaway `Registry` instances (fake slots); a test imports
  a fake slot module from tmp under the real name `cycles` and checks the globals are untouched.
- IN_CYCLE rule (orchestrator decision, pending owner confirmation): every statistical forecast
  has exactly one IN_CYCLE (separate `fixture/in_cycle` query, unconditional MATCH); cold-start
  forecasts have none (identity FOR + TARGETS + BASED_ON, `cycle` = launch week ISO id). Tested.
- Fixture deltas for 85123A / 2011-W32 / W30→W31 are distinct (price −0.45, lag_1 +0.08,
  rolling_4 −0.05, week_of_year +0.03, OTHER −0.02, theme_momentum +0.01); explain/change top 3
  = price, lag_1, rolling_4. FVA asserted with hand-computed values (docstring of
  `test_fva_by_planner_contract`): Olivia/promo expected n 2, mae_model 4.349061, mae_final
  7.0262529, fva −2.6771919; Sam/stock risk n 1, 7.799843 / 3.84988225 / +3.94996075.
- `--force` also requires the target strictly inside the stores folder (`committed_store.parent`):
  `FT_STORE=data` (or src, docs, data/processed) is refused; paths are resolved, so a symlink in
  stores/tmp pointing outside is refused. Tested.
- Merge-conflict hotspots: `("Cycle", "as_of")` in `DATE_PROPERTIES` (checked only where the label
  has nodes); test_scaffold PARAMS merged from `tests/params_*.py` (`tests/query_params.py`,
  conflicting duplicates raise; base entries in `tests/params_base.py`); `tests/conftest.py` loads
  every `tests/fixtures/plugin_*.py` as a pytest plugin (`fixture_graph` moved to
  `plugin_trail.py`). Documented in CLAUDE.md "Adding to the seams".
- `explain/change.cypher` comment: deltas sum to Δlog(value) − Δbase_value (body unchanged).

`make check`: 178 passed.

## 2026-12-04 (Fri): parallel tracks started

- SEAM committed (3dfe760) after FAIL → fix → fresh re-review PASS; two reviewer notes closed by
  the orchestrator (`--force` refuses `stores/tmp` itself; `ft build --step X` no longer imports
  other slot modules).
- Worktrees from 3dfe760: `../ft-track-a` (WP3), `../ft-track-b` (WP6), `../ft-track-c` (WP7a),
  each `uv sync`ed; A and B have base stores in their own `stores/tmp/track-<x>` (46 s each);
  `make check` 171 passed + 8 skipped (built-store tests) in each worktree.
- Track logs: `docs/progress-track-<x>.md`; ADR number ranges A 0007–0009, B 0010–0012,
  C 0013–0015; new plan §3 rows reported in the track logs and added at merge time.
- Pending owner decisions: IN_CYCLE rule for cold-start forecasts (applied, pending
  confirmation).

## Usage-limit plan (2026-12-05)

The 5-hour usage limit hit on 4 Dec night with 4 Opus agents running at once (tracks A/B/C +
WP3 reviewer, ~1.5 h of wall time). Work in progress survived on disk in each worktree.

**Rules from now on**
1. At most 2 builder agents at once. Track A (critical path WP3 → WP4 → WP5 → WP7b) always has a
   slot; tracks B and C share the other. Fresh reviewers (read-only, short) may run alongside
   (owner, 5 Dec).
2. Resume an interrupted agent with SendMessage (it keeps its context) instead of starting a new
   one that rereads everything. Reviewers stay fresh, but their briefs name exact files/sections.
3. Agents append to their `docs/progress-track-<x>.md` after each milestone, so an interruption
   leaves a written state, not only a transcript.
4. Before each launch, the "In flight" table below is updated; after each finish, it is cleared.
5. Every agent runs on Opus 5.5 at medium effort (owner decision 5 Dec; replaces the Sonnet-for-mechanical policy).

**If the limit hits:** work is on disk, uncommitted on top of the committed track HEADs
(track-a a22d725, track-b 9e94c86). An agent may stop mid-`ft build`/`ft eval`: first check
`pgrep -af "ft (build|eval)"` (kill nothing without the owner), then rerun the interrupted step
(writes are idempotent MERGEs; `ft build --step <name>` on the track store). After the reset,
resume with SendMessage in this order: track A agent (WP4 fix round), then track B (WP6 fix
round); each brief is in the "In flight" table and the owner-decision notes above. If the
session itself is gone, start fresh agents from these notes plus `docs/progress-track-<x>.md`
(the agents log milestones there). Then: fresh re-review of each round → merge B (rebase
--onto main f74bdcb, reset authors to noreply, check `%ae`, make check, update design.md query 4
and plan §3) → remind owner to push → merge A (same; update design.md planner section, plan §3
rows) → remind owner to push → WP5 (brief inputs above) on main.

**Priority if budget gets tight** (what to protect, in order): WP3 review/commit → WP4 → WP5
(E1, E2, E3a) → WP7a/WP7b (`make demo` without key, two-writer test) → WP6/E4 → WP8 → WP9. Stretch
items are dropped in the design-doc order (E3c, WASM viewer, quantiles, live-follow terminal).

**Rough budget:** a 5-hour window fits about 3–4 WP-sized Opus runs plus reviews at 2 parallel.
Remaining: WP3 review, WP6 finish + review, WP7a finish + review, WP4 + review, WP5 + review,
merges, WP7b + review, WP8, WP9: about 16–18 runs, i.e. 5–6 windows before Thu 10 Dec.

### Owner decision 2026-12-05: four planners (WP4 fix round, queued until the WP4 review ends)

1. New persona "informed planner" (simulated private information): overrides only SKU-weeks where
   actual sales exceeded the model forecast by a margin set in settings.toml, moving the forecast
   ~50% toward the actual with seeded multiplicative noise; 48 overrides if enough SKU-weeks
   qualify (else report the count). Labeled in the graph (Planner.persona), CSVs and README as
   "simulated, informed by future outcomes; positive FVA by construction".
2. Stockout fixer stays as-is; its negative FVA is reported honestly. ADR-0011 (owner-assigned;
   track B must not use 0011) records what was tried (4 drop definitions, 3 correction sizes,
   all horizons) and why it hurts.
3. Test: overrides never enter model training or features (they only adjust the final value
   used in FVA and explanations).
4. WP5 brief: FVA counts a missing SOLD row for the target week as 0 units (OPTIONAL MATCH +
   coalesce), so every override is counted.
5. At the track A merge: update the design doc's planner section.
Fresh reviewer re-checks the change before the merge.

### WP5 brief inputs (from the WP3 and WP4 reviews)

- FVA: a missing SOLD row for the target week counts as 0 units (OPTIONAL MATCH + coalesce);
  all overrides counted (owner rule).
- explain/change between c1 and c2 matches Changes with c1 < Change.cycle <= c2; revisions
  persist, so E3 ground truth scores only the transition into the change's cycle.
- model_bump AFFECTS all 300 SKUs: E3a's false-attribution rate must exclude the W34→W35 window
  or count the bump as correct there.
- Exclude the `horizon` driver from change attribution (or compare same-horizon pairs); OTHER is
  unattributed; add an E3 test that an organic pair gives no `model` attribution.
- explain/change gives `source` only when a Change exists; explain/history should filter
  `kind: 'statistical'` (from track C).

### Main history rewritten (owner, 2026-12-05)

Main was rewritten (author email → GitHub noreply) and pushed to origin; ids changed, content
did not. Tracks still sit on the old ids. Merge procedure for each track, only when no agent is
running in it: `git rebase --onto main <old base> track-x`, rewrite the track commits' author to
the noreply address (`--exec 'git commit --amend --no-edit --reset-author --date=...'`), check
`git log --format='%ae' main..track-x` shows only the noreply address, then merge.
Old bases: track-a 706c5c9 (= main 08b6cfe; done 5 Dec, now on main 11683da), track-b f74bdcb (= main 7e6b975). track-c was
merged, then its worktree and branch were removed (owner, 5 Dec; its tree equalled main d9e21e8).

### In flight (update before/after every launch)

| Agent | Worktree | State at last check |
| --- | --- | --- |
| agent clarity (self-describing history/explain fields, glossary, agent-smoke check) | ../ft-clarity, branch agent-clarity | running |
| WP5.3 report additions + review cleanup | ../ft-wp5-lineage, branch wp53-cleanup | running |

## WP7a: agent groundwork (track C, merged 2026-12-05)

Full track log moved to `docs/progress-archive.md` ("Track C log"). Done: `agent/tools.py` (read
tools + `record_override`, id `ovr:<planner>:<forecast id>`), `run_cypher` guard (tokenizer +
EXPLAIN plan check, read-only connection, row cap and timeout from `[agent]`, clamped), replay
format `forecasttrail.replay/v1` + `ft demo` (no key), MCP server (7 read tools, mcp 2.x
`MCPServer`, `python -m forecasttrail.mcp_server`), Bolt writer + `@cli` two-writer test, ADR-0013.
Review: FAIL (Bolt `tx.run` with `neo4j.Query` broke on neo4j 6.4.1; `make check` deselects
`@cli`) → fixed → fresh re-review PASS. Tests: `make check` 279 passed, 8 skipped; `@cli`
two-writer 2 passed. Plan §3 has the 8 `agent/*` rows.

Open, carried to WP5 / track B / WP7b:
- `explain/change` gives `source` only when a Change exists (drivers with lineage but no change
  show null); `explain/history` doesn't filter `kind: 'statistical'` (WP5).
- `analog/week1`: ISO-string week params and `description` (track B, in flight).
- WP7b: give the planner agent a read-only GraphWorker; decide whether `record_override` on
  the highest cycle that forecasts the week is intended; replay of `find_analogs(description=…)`
  loads fastembed unless an embedder is injected (fresh-clone demo path); MCP name
  (`forecasttrail-mcp` in the design vs module run) must match README/config snippet; rerun the
  `@cli` test after any Bolt change.
- Reviewer nits: timeout clamp untested; reject `row_cap`/`timeout_s` <= 0.
- From the WP6 review: `agent/tools.py` maps week1 `score = overlap`, but `analog/week1` now
  orders by `cosine`; switch the tool's score to `cosine` (WP7b).
- WASM: relate-wasm 1.5.0 has no API to open a `.rl` (only `opfs://` in a browser worker);
  affects the WP8 viewer.

## WP6: analogs, cold-start forecasts, E4 (track B, merged 2026-12-07)

Full track log moved to `docs/progress-archive.md` ("Track B log"). Done: `analog/` (day0 vector
+ theme + log-price score; week1 customer graph, launch-week buyers only, ranked by customer
cosine), cold-start curves and Forecasts (3,928 `kind: cold_start`, 19,640 BASED_ON, no
IN_CYCLE), `experiments/e4.py` (test launches only, paired bootstrap), ADR-0010, ADR-0005 "Score
scale" (curve weights use 2*score - 1 clipped at 0). Owner decisions applied: `launch_week_plus_1`
dropped (design query 4 and plan §3 amended at merge; agent tool now passes `launch_week` only
and scores week1 by `cosine`); purge gap (validation launches to 2010-11-04: 459 validation /
491 test / 214 none). Review: FAIL (missing goldens) → fix round → fresh re-review PASS.
Tests: `make check` 346 passed with the track B store. E4 numbers live in
`eval/results/e4.csv` (README takes numbers only from `make eval`).

## WP3 + WP4: cycles, model, SHAP, simulation (track A, merged 2026-12-07)

Full track log moved to `docs/progress-archive.md` ("Track A log"). WP3: 12 weekly cycles
(2011-W30..W41), one LightGBM tweedie model per cycle with horizon as a feature, conformal
p10/p90, SHAP top-5 + OTHER on the log scale with `Cycle.base_value` (ADR-0007). WP4: 49
injected changes (24 data revisions, 24 price changes, 1 model bump at W35 affecting all 300
SKUs), applied as known at each cycle; four simulated planners with 48 overrides each
(christmas_booster, stockout_fixer, random_tweaker, informed_planner; ADR-0008, ADR-0011);
christmas_weeks re-derived from 2010 only ([39, 48]); cycles rewrite 1,654 s → 108 s (stale
DRIVEN_BY cleared in its own transaction). Reviews: WP3 FAIL only on a base flake (fixed on
main) → PASS; WP4 PASS, four-planner fix round re-reviewed PASS; at merge the fixer persona text
now states its measured result and the informed ratio skips zero forecasts. Design doc planner
section and plan §3 rows updated at merge. Tests: combined tree 408 passed (track A store) and
402 passed (track B store). FVA numbers come from WP5 / `make eval`.

## WP8 part 1: full build, lean export, viewer (track D, merged 2026-12-07)

Full track log moved to `docs/progress-archive.md` ("Track D log"). Full clean build of all four
steps in ~11 min (0 retries). `ft export`: relate clone → verified single `.rl` (counts and
properties = source minus the drop list), Python rebuild fallback; lean export 43.8 MB (46.2
before; embeddings ~31 MB). Clean-build rule enforced by a store fingerprint. `ft export-json` +
static Cytoscape viewer (vendored 3.30.2), default demo SKU 22139 / 2011-W40. ADR-0019.
Review: PASS; at merge the orchestrator fixed three review notes (size limits checked before
replacing the destination, fingerprint covers `.relate/schema`, `stores/*.partial*` ignored).
Open follow-ups: viewer not yet opened in a real browser; compare the vendored file's sha256
with jsDelivr's; the track-d store's build record is invalid after the fingerprint change
(rebuild from scratch before the final export, which is planned anyway). CI note: store tests
skip in GitHub CI until the committed `.rl` exists. CI green on 804b56c (owner, 7 Dec).

## WP5: explain/FVA queries, E1, E2, E3a, FVA (merged 2026-12-07)

Full log moved to `docs/progress-archive.md` ("WP5 log"). Final `explain/*` and `fva/by_planner`
queries with goldens; Cypher-only explainer (up to 3 drivers + a base_value row, horizon
excluded, ADR-0016); E1/E2/E3a/FVA with bootstrap CIs in `eval/report.md`, every number
generated from `eval/results/*.csv`. E3a scored per ADR-0017 as amended by ADR-0020: exact
counterfactual refit per cycle (max refit error 0.0 on all 12 cycles), effect strata, decoys
written only into a scratch copy of the store (decoy revisions named 89% of the time: the
explainer matches at source level, which WP5.3 lineage addresses). `ft eval e3a` ~1 min 44 s.
Reviews: round 1 FAIL (by-construction E3a numbers) → round 2 FAIL (counterfactual.py untested)
→ round 3 PASS. `make check` on the rebased tree (full track-d store): 485 passed, 4 skipped (no
exported `.rl`), 2 deselected. Follow-ups for WP5.3 (non-blocking review notes):
`tests/test_counterfactual.py` derives the mismatch factor from `e3a_refit_tolerance` and the
horizon count from `cycles.horizons` instead of 1.001 and 4; test (d) compares with the stored
forecast directly; optional independent refit in (e); report wording "the price shift crossed no
split threshold" instead of "the model does not split on price". With track-a, 4 WP8 viewer tests
fail (no cold-start forecasts), so `make check` needs a full store: the next step builds one into
`stores/planning`.

## E4 docs round (merged 2026-12-07)

Full log in `docs/progress-archive.md` ("E4 docs round log"). ADR-0005 records the analytic
decomposition (with tuned values fixed, day-0 analogs and vector-only kNN differ only by the
launch-price penalty; theme weight 0; shrink is week-1 only), the negative week-1 customer-overlap
finding (tuned mix 0; design query 4 kept as an explored option) and the pre-committed
"themes forced on" sensitivity row (committed alone as 67727a3 before any run). Result
(eval/report.md E4): forcing w_theme = 0.025 changes nothing measurable vs the full method (both
CIs include 0) and still beats vector-only kNN (price penalty kept); method unchanged. Tuned values
and the six original E4 rows identical. `stores/planning` fingerprint VALID after `ft eval e4`.
Review: PASS. Follow-ups (non-blocking, queued for a small round): gate the decomposition sentence
in report.py `_e4` also on w_price > 0 and on the vector_knn - analog CI excluding 0; tests assert
the forced curves use the forced params (differ from analog on a launch with shared themes) and
that the sensitivity CIs use the same draws as the main table. Cytoscape vendored file sha256
matches jsDelivr 3.30.2 (WP8 follow-up closed).

## WP5.3: week-level lineage (ADR-0022, merged 2026-12-07)

Full log in `docs/progress-archive.md` ("WP5.3 log"). Pre-registered ADR-0022 (committed alone,
8b9b7f8). Date arithmetic works on relate-db 1.5.0, so driver read windows are derived in Cypher;
210 ALTERS edges by diff. Gates G0-G3 pass (old arm byte-identical; exactness test; ADR-0020 decoy
false attribution 0 by construction). Criteria FAILED as pre-registered: S1 data_revision material
top-1 0.965 -> 0.781 (drop 0.184 > 0.10; price_change unchanged 0.422); S2 1 of 900 model_bump
pairs differs (the SKU's own revision no longer named). Read-week diagnostic 0.947 -> 0.583
(explanations are only as reliable as the change log). The 10 lost true positives were carried in
the old arm only by non-reading drivers (sku_age 8, lag_52 1, theme_momentum 1); this is an
interpretation, not a pass. Per ADR §4 and the owner: no retuning; v1 (`explain/change`) stays the
default; v2 stays callable for comparison; the README omits the v2 option and describes lineage as
a measured trade-off. Owner ACs added: e3a never opens its source store writable (only the scratch
copy); the full non-LLM eval leaves the build fingerprint VALID (slow test, 8 min 53 s), so
`make check` excludes slow tests and `make check-full` (~11 min) is REQUIRED before every merge
into main and before `ft export`. `make check-full` on 9ae4a44: 512 passed, 4 skipped. Explanation
evidence (MOVED effect) is done right after WP7b, since lineage failed (in flight, `../ft-moved`).
`stores/planning` must be rebuilt (the simulation step now writes ALTERS). Review non-blocking
notes queued for a cleanup round: shrink the 421 KB pair-deltas golden; G0 in-run check is
self-referential (git diff is the evidence); lost-TP count column format; "interpreted as" wording
and the read-week decoy decisions in the ADR note; generic fallback store in the fingerprint test.

## WP7b: agent integration (merged 2026-12-08)

Full log in `docs/progress-archive.md` ("WP7b log"). Owner scope change (no API key): `make demo`
calls the planner tools directly (no LLM, no network; replay removed); planner agent defaults to a
local Ollama model (qwen3:8b, fallback qwen3.5:latest; thinking off and `<think>` stripped,
tested); Anthropic/OpenAI optional via `.env`; `make agent-smoke` outside `make check` (passed once
against local Ollama with read-only tools). `forecasttrail-mcp` console script is the primary agent
path (snippets in `docs/mcp/`; a live Claude Code/Desktop session not yet tested). `list_scope` +
`ft` tool CLI (same functions), out-of-scope messages naming the scope (tested per case).
`run_cypher` proven read-only: relate-db 1.5.0 lets a write run inside an explicit transaction on a
read_only connection and refuses it only at commit, so `run_cypher` runs auto-commit (refused at
once); tests for CREATE/MERGE/SET/DELETE/DETACH DELETE leave counts, a property checksum and the
file fingerprint unchanged. `record_override` only for weeks after the latest cycle (ADR-0013
amendment). `make writers` without LLM on a scratch copy (PASS, 0 conflicts). Explain version
selector (single config default v1; v2 enabled by the MOVED branch). Review: PASS (combined with
the E4 follow-ups, also PASS). At merge the orchestrator fixed width-dependent truncation in the
demo tables (57ea53d: identifiers and numbers are never cut; only free text wraps); `make
check-full` on 57ea53d: 623 passed, 4 skipped; `pytest -m cli`: 3 passed. Store copies must include
`.relate.lock` and `.relate.writer` (a read_only open needs them).

## Explanation evidence: MOVED effect edges (ADR-0023, merged 2026-12-08)

Full log in `docs/progress-archive.md`. `(Change)-[:MOVED {effect}]->(Forecast)` written in the
simulation step from the ADR-0020 counterfactual (same code as E3a; effect = (value - value_cf) /
value, shown as ×value/value_cf), only for real changes with a nonzero effect: 1,375 edges
(data_revision 96, price_change 79, model_bump 1,200; 4 price changes moved no forecast of their
cycle). Build +~93 s (12 refits, max refit error 0). Both explainers return each named change as
{description, effect, effect_cycle, joint_with}; tool, MCP, `ft explain`, `make demo` and the viewer
show "this change moved this forecast ×r", or for a window wider than one cycle "moved the <cycle>
forecast (where the change entered) ×r". v2 (`explain/change_lineage`) callable, v1 default. E3a CSVs
unchanged. Review: FAIL (wide-window label said "this forecast") → fix → PASS. Gate on the fix:
`make check-full` 636 passed, 4 skipped; `pytest -m cli` 3 passed. Future work (ADR-0023): effect on
the explained forecast itself needs per-cycle refits (build cost). Non-blocking follow-ups: viewer
evidence keys untested in test_export; the wide-window built-store test can skip silently if the
seed changes; no query-level test with joint_with > 0. The committed `.rl` and `viewer/data` predate
MOVED: regenerate from one clean rebuild (`make build`, `make export`, `make export-json`).

## WP5.3 report and cleanup round (2026-12-07, branch wp53-cleanup)

Owner decision: WP5.3 accepted as pre-registered; v1 stays the default; the report keeps both arms.
Report/code/test/doc only; eval/results CSVs unchanged (no `ft build`, no `ft eval`). report.py now
derives from the CSVs: the lost-TP count by old-arm carrying driver (parsed from the lost rows'
pair text), a sentence labelled "Interpretation (not a measured result)", a one-line S2 model_bump
explanation (from e3a_lineage_cases.csv via `e3a_lineage.differing_pairs`, the S2 definition), the
G0 wording (compares with the files in the results dir at run start; not with git; no git test,
as main moves), integer "Pairs" in the lost table, and the read-week readers from
`features.driver_reads`. S1 limit moved to `eval.e3a_lineage_s1_max_drop = 0.10` (ADR-0022 §4,
same value, same CSV text). Pair-deltas golden restricted to the 4 SKUs of the lineage cases
(`GOLDEN_SKUS` in tests/goldens_lineage.py; `total` still counts all rows); the query is unchanged.
Fingerprint test uses only the working store (FT_STORE / settings). ADR-0022 phase-B note: sku_age
paragraph titled "Erratum" with "interpreted as" wording, read-week decoy decisions recorded;
pre-registered text and status unchanged. New tests: tests/test_report_lineage.py.

## Agent clarity: self-describing history / explain output (2026-12-08, branch agent-clarity)

Owner: qwen3:8b read `forecast_history` for 22139 / 2011-W40 and said "the forecast for 2011-W40
itself is not directly listed" (every row is a W40 forecast made in another cycle). Fixed in the
tool layer (CLI, MCP, planner agent and demo all share it). `forecast_history` now returns
`for_target_week`, a one-line `meaning`, and points with `made_in_cycle`, `horizon_weeks`
(target week - cycle week, the calendar convention target = cycle week + h; equals Forecast.horizon),
value, p10, p90. `explain_change` returns `for_target_week`, `from_cycle`, `to_cycle`, `meaning`;
the MOVED per-change fields (`change_effects`, `change_effect_cycles`,
`change_effects_joint_with`) are unchanged. Tool inputs keep their names (`target_week`,
`cycle_from`, `cycle_to`); query columns (plan §3) unchanged, so no query goldens changed.
Planner prompt gained a 3-line glossary (cycle, target week, horizon). `ft history` / demo table
columns: "made in cycle", "horizon (weeks)". `make agent-smoke` also fails (exit 1) when the
answer contains a phrase from settings [llm] `smoke_missing_phrases` (case-insensitive); unit test
plus a stubbed-answer CLI test. Live run on local Ollama qwen3:8b (read-only tools): PASS, answer
lists each cycle with its horizon. Not caught by the check: the same answer called W39's p10-p90
"the narrowest" interval, which is wrong (it is the second widest).

## WP8 final: viewer effect tests, browser check, README GIF (2026-12-08, branch wp8-final)

Effect-field tests (follow-up from ADR-0023): tests/test_viewer_effect.py. JSON side on the fixture
graph and `_evidence` (effect_cycle = booking cycle, on_displayed_forecast iff effect_cycle = c2,
joint_with int >= 0, MOVED target in effect_cycle). JS side: app.js `effectText` read as text and,
when `node` is on PATH, cut out and run on five cases ("this forecast", "the <cycle> forecast (where
the change entered)", "together with N other change(s)", no effect, HTML escaping). Browser check
(headless Chromium via playwright 1.65.3, dev dependency; `make browser` downloads
chromium-headless-shell to ~/.cache/ms-playwright, no sudo): JSON exported read-only
(`ft export-json --store <rebuilt store> --out stores/tmp/...`) from the rebuilt store. Shot (a):
22139 / 2011-W40, cycles 2011-W36 -> 2011-W37, simulated data_revision (2011-W37) "moved this
forecast ×1.37", MOVED edge drawn. Shot (b): christmas_booster override from cycle 2011-W38 (+20%,
FVA -15.1266), SIMULATED, "forecast of cycle 2011-W38 (not the displayed forecast)". `make
viewer-gif` (settings `[viewer.shots]`: SKU, week, cycles, override cycle, size, frame delay,
out_dir, name) checks these texts and writes docs/img/viewer_22139_{a,b}.png and
viewer_22139.gif (6 frames). New marker `browser` (excluded from `make test`, `test-full`, CI);
`make test-browser`: 2 tests. The committed docs/img files come from that read-only export;
rerun `make viewer-gif` after `make export-json` if viewer/data changes.

## Interval wording: p10-p90 is a prediction interval (2026-12-08, branch pi-wording)

Owner request: the agent called p10-p90 a "confidence interval". Checked: both kinds are the
10th/90th percentiles (nominal 80%). Cycle forecasts: split conformal, per-horizon quantiles
(0.1, 0.9) of log1p residuals (`[forecast] quantiles`, ADR-0007; measured coverage 0.80).
Cold start: per mode and week, empirical 0.1/0.9 quantiles of actual/forecast on the validation
launches, used as multipliers (ADR-0010); test coverage in e4.csv is 0.94 (day0) / 0.95 (week1),
above nominal. Wording "nominal 80% prediction interval for actual sales (not a confidence
interval)" in the forecast_history `meaning`, the planner glossary, the tool / MCP docstrings, a
caption on the `ft demo` history and cold-start tables, and the viewer cold-start header
"80% prediction interval (p10–p90)" with a title tooltip. New test: glossary and meaning say
"prediction interval" and name "confidence interval" only negated. docs/img not regenerated.

## 8 Dec: CI fix, viewer JSON, committed store

- CI #7/#8 failed on GitHub only: Typer/Rich force colour there (GITHUB_ACTIONS/FORCE_COLOR read
  at import), so substring checks on CLI output missed. Fixed in the tests: `tests/fixtures/cli.py`
  runs every CliRunner call with NO_COLOR=1, TERM=dumb, COLUMNS=200 and strips ANSI. Browser tests
  skip when headless Chromium is not installed. Gate: `make check-full` under
  GITHUB_ACTIONS=true FORCE_COLOR=1 (650 passed) plus a CI-exact run in a fresh clone (no stores/,
  no data/raw, FT_STORE unset, empty HOME): 578 passed, 78 skipped. CI #9 green.
- Viewer JSON re-exported from the clean rebuilt stores/planning (MOVED evidence included);
  `make viewer-gif` reproduces docs/img byte-identically from it. GIF awaits owner review.
- `make export`: lean `stores/forecasttrail.rl` 43.9 MB (43,859,968 bytes), counts match, under the
  47 MB PCA trigger (no PCA). `pytest -m store` and test_export pass on it; `make demo` runs on it.

## 8 Dec: explain output grouped by change (presentation only)

- `explain_change` now returns `changes` (each logged change once: `effect_ratio` first, then
  `vs_without_change` ("+37.1% vs. without the change"), `description`, `effect_cycle`,
  `joint_with`, `reached_via` = [{`driver`, `factor`, `reads_changed_weeks`}]). Owner rule: the
  stored effect ((value - value_cf) / value) is not returned (0.27 would read as +27%; it is
  x1.37); the demo formats from the ratio; tested on meaning, glossary and docstrings;
  `drivers` keeps driver, factor, source, overrides (the per-driver change fields are gone, no
  repetition). Pure grouping in `explain.group_changes`. v1/v2 queries and goldens unchanged.
- Same grouping in `make demo` / `ft explain` ("Logged changes (simulated)" with "reached via:"),
  the MCP and agent docstrings, the planner glossary, `meaning`, and the viewer's evidence table
  (`evidence[].drivers`); viewer JSON re-exported (identical from stores/planning and the .rl).
- Review fix (second commit): `reads_changed_weeks` was "v2 names it", which also needs
  |delta| > eps, so a reader below eps read as "does not read". Now it is the week test alone: the
  change's ALTERS weeks (new `explain/change_alters`, EXPLAIN test + golden) inside the driver's
  read window (`explain/driver_reads`, `DriverReads.contains` from `sim.last_known_week`, the
  helper E3a's lineage analysis uses). Readers are listed first in `reached_via`; false reads
  "does not read the changed weeks". Fixture test: rolling_4 reads an altered week with |delta|
  below a raised eps: flag true, v2 silent.
- Demo on the committed store: the 22139 revision (W36 -> W37) is listed once, x1.37, reached via
  rolling_4 (reads the changed weeks), sku_age (does not read the changed weeks).

## 8 Dec: viewer GIF fixes (owner request before WP9, rounds 1 and 2)

- Default Explained-change view is the explanation subgraph (compared forecasts, explanation
  drivers + sources, logged change, override branch dimmed), computed in app.js from fields
  already in the JSON (`explained`, `explanation[].changes`, element kinds and edges; no export
  change). Toggle "Show all drivers and cycles" draws the full graph. Layered left-to-right preset
  layout Change -> Source -> Driver -> Forecast, columns stacked label-overlap-free; path edges
  thick orange, the rest dimmed; edge labels on hover/select only. Cold start keeps breadthfirst
  with ranks spread so labels clear.
- Side panel (outside the Logged-changes table): "Why it changed", factors ×1.33, "other drivers
  (combined)", FVA "−15.1 units: override hurt" (verdict by sign of the JSON FVA rounded to 1 dp,
  words in `FVA_VERDICT`), "forecast made in W37 for W40". Helpers fmtFactor / fmtFva /
  plainForecast / plainDriver are ready for the regrouped evidence table. Long ids in the
  selection table wrap.
- Overlap check: pairwise `renderedBoundingBox({includeLabels: true})` of all nodes, default and
  full view, 1280x760 and 1024x700, on the committed viewer/data path 22139
  (`test_viewer_node_labels_do_not_overlap`, also asserts the default-view node set and classes);
  `make viewer-gif` refuses to write on any overlap.
- GIF: 6 frames 1280 wide, as tall as the longest side panel of any frame (`height` is a minimum;
  1117 px today), each with a caption bar from `[viewer.shots.captions]`, numbers from the JSON:
  path, (a) "1. A late order moved this forecast ×1.37", MOVED edge, (b) "2. A simulated planner
  override cost 15 units", planner, full graph (toggle on). New tests: captions from JSON (fixture
  and committed data), JS panel formatting in node, overlap + default view in the browser.

## 8 Dec: viewer round 3 (after explain-grouping merged)

- gif-fix rebased onto main dcdc46c (only docs/progress.md conflicted); viewer JSON re-exported
  read-only from forecasttrail/stores/planning: identical to main's.
- Logged-changes table keeps main's grouping and reads wording; adds plain kind/week and the
  reached-via factors as ×1.14. The effect cell stays effectText ("moved this forecast ×1.37",
  ratio only), still checked by `make viewer-gif`.
- Selection panel: plain summary per kind by default, "Raw fields" collapsed (<details>), effect
  shown with "effect = (value − value without the change) ÷ value". Browser test
  `test_viewer_selection_plain_then_raw`: the change sentence comes from the JSON, contains no raw
  effect number (0.2704, 0.27, 27%), raw fields closed and carry the definition; forecast, driver,
  override and planner nodes have a plain summary too.
- GIF regenerated (6 frames, 1280x1053; panel is shorter with raw fields collapsed).
  make check 588 passed / 74 skipped; -m browser 4 passed; with FT_STORE (read-only), file by
  file: test_viewer_effect 14 passed, test_export 34 passed.

## 8 Dec: viewer polish (owner follow-up round, branch gif-polish)

- Captions: (a) "1. A simulated late order moved this forecast ×1.37", (b) "2. A simulated planner
  override cost 15 units". The (b) verb follows the FVA sign (`fva_verbs` in [viewer.shots]:
  negative "cost", positive "added"); an FVA that is missing or rounds to 0 units raises ShotError.
- Graph aligned to the top of its pane (no blank band above it); forecast labels never wrap.
- Overrides table: planner "Christmas booster (simulated)" (derived from the id + simulated flag),
  "applies to" "W38 forecast (other cycle)", FVA + verdict on one line in its own row.
- One rounding rule, half away from zero, floor(|x|·10^d + 0.5)/10^d with the sign of x, in app.js
  (`roundHalfAway`, used by every formatted number) and viewer_shots (`round_half_away`, page check
  and captions; Python's round() is half to even). Tested on .x5 values in pytest and in node
  (JS equals Python, incl. 15.15, 1.005, 2.675).
- GIF regenerated: 6 frames, 1280x1001. make check 591 passed / 74 skipped; -m browser 4 passed;
  FT_STORE read-only file by file: test_viewer_effect 17 passed, test_export 34 passed.

## 8 Dec: viewer final round (branch gif-final)

- Legibility at README width: capture 1040 px wide, graph labels 16 px, panel 14 px. Measured in
  the browser per frame (font px × 880 / 1040; graph labels only in default-view frames):
  ×1.37 11.8, −15.1 units 11.8, "2011-W36: 82.7" 13.4, "2011-W37: 160.2" 13.4, "measured effect
  ×1.37" 12.5 (min 11, `min_readable_px`). `make viewer-gif` refuses below it.
- "Why it changed" sorted by |ln factor| desc, base_value last (shown, not hidden).
- Measured effect: thin dashed MOVED edge, "measured effect ×1.37", routed below every node by
  two control points; change label above its node; planners in the Source column. Check
  `MOVED_CROSSES_JS` (sampled curve vs path edges) in viewer-gif and a browser test that also
  proves it fires on a straight edge across the path.
- "Reached via": one driver per line, "✓ reads changed weeks" / "✗ doesn't" (true statements;
  full wording as tooltip), readers first as exported; drivers in a row under the change.
- Planner node label "Christmas booster (simulated)"; graph stretches to fill the pane height.
- One rounding module `forecasttrail/fmt.py` (round_half_away, fixed) used by viewer_shots and the
  CLI demo (all its formatted numbers); JS twin test unchanged.
- Viewer export option (a): every SKU with an explained path (6, default 22139) and 100 of 491
  cold-start test launches (every 5th by (launch_week, sku) + default 23167 = [demo] SKU), rule in
  `pick_cold_launches`, settings `[viewer] cold_start_target`, `candidate_limit` (safety cap,
  hitting it fails). Sizes: cold_start.json 1241 KB, paths.json 81 KB, fva.json 1.3 KB, total
  1.29 MB; max_json_mb stays 2.0. Re-exported read-only from forecasttrail/stores/planning.
- Gates: make check 596 passed / 74 skipped; -m browser 5 passed; FT_STORE read-only, file by
  file: test_viewer_effect 20, test_export 37, test_moved 9, test_wp7b_cli 37 passed.

### gif-final review fixes

- ADR-0019: paths = every SKU with a candidate (capped by candidate_limit, hitting it fails);
  cold-start rule stated. Cold-start keep list is only `[demo] cold_start_sku` (listed first);
  `pick_cold_launches` de-duplicates by SKU (earliest launch week). Re-export read-only: identical.
- MOVED curve: control points computed against the node-border line cytoscape uses (they were
  off by up to 20 px), routed under every node, up the gutter right of the target's column and
  level into the target; clears the W38 label and the ADJUSTS edge. Shot check now samples the
  curve against path + ADJUSTS edges and every other node + label box, in both views.
- byImpact guards non-finite / non-positive factors. New tests: MOVED style (dashed, thinner),
  planner rendered label, demo half-away rounding (pct(1.0625) = +6.3%, ×1.125 -> ×1.13),
  candidate_limit cap raises, one entry per SKU.
- Font px at 880: ×1.37 11.8, −15.1 units 11.8, forecasts 12.9, measured-effect label 13.7.
- Gates: make check 599 passed / 74 skipped; -m browser 5 passed; FT_STORE file by file:
  test_viewer_effect 21, test_export 39 passed.

## 8 Dec: WP9 submission docs (branch wp9)

- README rewritten (pitch, badges, GIF, three commands, tour, results incl. negatives, adapting
  section, limitations with the three blocking coupling items), docs/video-script.md (8 beats),
  docs/devpost.md, docs/adapting.md, technical report (docs/technical-report.md + PDF via
  `make report-pdf`), GitHub Pages workflow (manual, enable when public).
- Fresh-clone run following only the README (empty HOME and uv cache, no stores/ or data/raw):
  `make setup` 43 s + `make demo` 3 s = 46 s to the first demo table; `make viewer` HTTP 200.
  The doctor's "Raw dataset: todo" is expected (the demo reads the committed .rl).
- Number tests: README decimals must be number tokens of eval/report.md and estimate [CI] triples
  must match verbatim; video/devpost/report numbers likewise, spoken roundings only via an explicit
  mapping. Integers and "%" values are not checked.
- Review fixes: E3a data-revision verdict states source-level linkage and decoy blame; Results
  intro labels E3a/FVA as simulated; video rigor table says "fakes outside the model's read weeks"
  and "injected (simulated) causes".

## 8 Dec: final video script (branch video)

- Owner's final 8-beat script in docs/video-script.md; number map: times 1.37, 15 units, 48 tries,
  96.5 percent / 96.5%, 42% (price changes), 82.7, 160.2; "under a minute" tied to the 46 s badge.
- E3a rerun timing for the on-screen command `make build && uv run ft eval e3a`, on a clean clone
  of main (32 cores, embedding model already cached, no raw-data download: the build reads the
  committed data/processed/): build 615 s, e3a 125 s, total 740 s. eval/results/e3a*.csv and
  eval/report.md reproduce the committed numbers; only the run-time fields differ.

## 10 Dec: fva_report returns the bootstrap CIs and a verdict (branch fva-ci)

- Problem: fva_report had no uncertainty, so the MCP agent said the three heuristic planners
  "made accuracy worse"; their CIs include 0, so the fair wording is "did not help".
- fva_report rows now carry fva_lo, fva_hi (95% bootstrap CI) and verdict: "helped" (lo > 0),
  "hurt" (hi < 0), otherwise "did not help (CI includes 0)"; the report has a `meaning` line.
  Computed at call time from the store: new query fva/override_errors (one row per override, id
  order; no parameters, like fva/by_planner, it scores every override) plus
  agent.tools.with_fva_cis, which `ft eval fva` now calls too (same resamples, seed and order).
  The tool reads no eval/results file. Cost: 192 overrides x 2000 resamples; a warm fva_report call took 0.02 s.
- By planner on the store: christmas_booster -5.09 [-11.83, 0.91], stockout_fixer -4.35
  [-9.24, 0.86], random_tweaker -1.49 [-6.97, 2.62] (all "did not help (CI includes 0)");
  informed_planner 66.19 [41.66, 96.09] "helped" (by construction). Same as eval/report.md.
- MCP tool docstring and PLANNER_INSTRUCTIONS tell the agent to use the verdict wording.
- Tests: verdict rule (unit), CI check, MCP output fields (fixture), tests/test_fva_ci.py (store:
  CIs equal eval/results/fva.csv and eval/report.md; override_errors equals the eval inputs),
  new golden queries/golden/fva_override_errors.json. `ft eval fva` reproduces fva.csv exactly.
- Not changed (scope frozen): the viewer FVA tab (viewer/data/fva.json not re-exported) and the
  `make demo` / `ft fva` table; adding CI and verdict columns overflowed the table at 100 columns.

## 10 Dec: explain completeness (branch explain-complete)

- Owner's live MCP test: explain_change factors did not multiply to the forecast ratio (21913
  W35, W33 -> W34: 1.72 vs 1.66; 22139 W40, W36 -> W37: 1.78 vs 1.94). Cause verified on the
  store: explain/change keeps the top 3 drivers (horizon excluded) + base_value; the stored
  decomposition is exact (log value = Cycle.base_value + sum of stored DRIVEN_BY.shap, ~1e-14;
  Forecast.value is the raw model output).
- Fix (ADR-0016 note): explain/change and E3a unchanged; `explain.complete_rows` appends
  "remaining stored drivers: <sorted names> (combined)" (owner's label), factor = (v2 / v1) /
  product of the other factors, source null, no changes, `combines` = the names. New query
  explain/pair_forecasts (params module, two goldens). Tool/MCP meaning text, `ft demo` and the
  viewer panel (row last) show it; OTHER keeps its label.
- 21913: OTHER ×1.2244, price ×1.1954, rolling_4 ×1.1692, base_value ×1.0060, remaining (lag_2,
  lag_52, rolling_12, week_of_year) ×0.9654; product = ratio 1.66207. 22139: sku_age ×1.3325,
  OTHER ×1.1653, rolling_4 ×1.1393, base_value ×1.0039, remaining (christmas_season, lag_52,
  rolling_12, week_of_year) ×1.0901; product = ratio 1.93585.
- All 9,900 consecutive-cycle pairs E3a scores (eval/pair_driver_deltas) multiply to the ratio (relative 1e-9; max 4.4e-16); the
  6 viewer paths within display rounding. E3a rerun read-only: every e3a*.csv identical except
  the run-time fields. viewer/data/paths.json re-exported (only the new rows); viewer shots and
  GIF regenerated (panel gained the row; captions unchanged and still true).
