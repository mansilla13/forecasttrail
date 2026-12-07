# Track D progress (WP8 part 1: store, export, viewer JSON)

## 2026-12-07: full store built (stores/tmp/track-d)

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

## 2026-12-07: export (`ft export`, ADR-0019)

`ft export --out stores/tmp/track-d-export.rl`: relate clone, 6.5 s, counts match.
**Size 46,186,496 bytes = 46.2 MB (44.0 MiB)**: under the 50 MB limit and the 47 MB PCA trigger
(either unit), so no PCA. Without `Product.desc_emb` (measured on a throwaway clone): 15.0 MB, so
the embeddings are ~31 MB of it. Headroom to the trigger is only ~0.8 MB (decimal): re-measure
after WP5 merges.

## 2026-12-07: viewer JSON (`ft export-json`) and viewer/

paths.json 35.4 KB (3 SKUs: 22139, 21916, 21902), fva.json 1.3 KB, cold_start.json 12.7 KB
(23167). JSON from the directory store and from the .rl are byte-identical. Finding: on the real
store no override sits on the same forecast as a logged change in its window (27 override/change
pairs, none in the window), so a demo path takes the override from any cycle of the same SKU and
target week (export/demo_candidates).

## 2026-12-07: tests and check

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
