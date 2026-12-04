# ADR-0004: Drop exact duplicate rows (cleaning rule 7)

- Status: accepted
- Date: 2026-12-04

## Context
The raw Online Retail II file (1,067,371 rows over both sheets) contains 34,335 rows that are
exact copies of an earlier row: same invoice, stock code, description, quantity, timestamp,
unit price, customer and country. We judge them double-recorded invoice lines, not real repeat
purchases: a genuine second line on the same invoice for the same item at the same second and
price is not plausible at this scale.

The WP1 cleaning rules (1-6) kept them, so they counted in `weekly_sales.qty`/`revenue` and in
`customer_product.qty`. Measured on the WP1.1 run (old vs new parquet):
- rows: 3.2% of raw rows; total weekly `qty` +1.9%, revenue +2.4%;
- per SKU, `qty` inflation is median 0.7%, p90 4.3%, p99 14%; 32% of SKUs have none;
- `customer_product.n_orders` is unaffected (it counts distinct invoices, and every
  duplicate sits on the same invoice as its original).

So the inflation is small on average but not uniform: the median SKU is inflated by 0.7%, but
1% of SKUs (p99) are inflated by 14% or more. That skew is what justifies the rule: a few SKUs
carry most of the inflation, enough to move revenue ranks (forecast set) and weekly prices,
which a uniform scaling would not.

## Options
1. Keep the duplicates (WP1 behavior): no judgment call on the source, but volumes are
   overstated unevenly across SKUs and the "exact duplicate" count had to be explained as a
   caveat in the provenance table.
2. Drop them, keeping the first occurrence: volumes reflect distinct invoice lines.

## Decision
Drop exact duplicates as cleaning rule 7 (`ingest.clean.drop_exact_duplicates`), keeping the
first occurrence. "Exact" means all eight source columns equal as published (before trimming
or upper-casing, so rows that only become equal after normalization are kept).

Rule 7 runs **first**, on the raw rows, before rules 1-5: every later "after rule N" count is
then net of duplicates and the rule's own count equals the raw duplicate count (34,335). The
rule number stays 7 so rules 1-6 keep their numbers in the design doc, tests and provenance.

## Consequences
- Row counts after each rule drop by about 33-34k (see data/README.md); products, customers,
  weeks, `customer_product` pairs and the launch set (which depends only on `first_sale`) are
  unchanged.
- Forecast set (top 300 by pre-cycle revenue): 299 SKUs overlap; one swap at rank 299-300
  (`21329` out, `21507` in); ranks shift by at most 9 places.
- Weekly prices change in 305 SKU-weeks (the weighted median moves when duplicates are removed).
- Risk accepted: if some duplicates were real repeat lines, we undercount them by at most
  1.9% of volume. The count is recorded in provenance on every run.
