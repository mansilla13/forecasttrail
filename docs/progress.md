# Progress log

Live log: newest entries at the bottom. Full history up to WP1.1 (decisions, measurements, review
findings) is in `docs/progress-archive.md`; open it only when a brief points you there.

## State at 2026-12-04 (Fri), end of day

| WP | Status | Commit |
| --- | --- | --- |
| WP0 scaffold | done | 9012cdd |
| WP1 ingest | done, reviewed (fail → fix → pass) | 2558959 |
| WP1.1 rule 7, launch price, curve_complete; retry policy; ADR-0005 | done, reviewed (pass) | 6dc1264 |
| WP2 base graph + embeddings | next (data-engineer, Opus) | |

`make check`: 90 passed. Relate CLI v1.5.0 on PATH; two-writer `relate serve` risk check PASS.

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
- Open risks: WASM viewer, store size (WP2), explain query speed (WP5).
