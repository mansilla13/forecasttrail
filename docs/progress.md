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
- SEAM (from WP2 review): `ft build --force` trusts `paths.working_store`; also require it to be
  inside the repo and not an ancestor of `committed_store`. `graph/build.py` FILES duplicates
  `ingest.pipeline.output_paths`: reuse it.
- WP6 (optional): theme keyword false positives (~50 of 6,338: EGG CUP→EASTER, TEA TOWEL→TEA,
  LIGHT PINK→LIGHT, STAR WARS→STAR); a stop-phrase list if the theme bonus matters in tuning.
- Store size: decide before WP8 between a compact snapshot format for vectors (test first) and
  leaving `desc_emb` out of the committed `.rl` (recompute at load).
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
