# E4 docs round (branch e4-docs, from main c01edc1)

Owner decisions 2026-12-07: analytic decomposition of the day-0 gain, negative week-1 customer
finding, one pre-committed sensitivity row ("themes forced on").

## Milestones
- [x] Phase 1 (docs only, no runs): ADR-0005 section "What the day-0 gain comes from" with
  (a) decomposition, (b) negative finding, (c) pre-commitment of the sensitivity row; design doc
  query 4 marked as an explored option. To be committed alone before phase 2.
- [ ] Phase 2: sensitivity row in E4 code, `ft eval e4` on stores/planning, report.md regenerated,
  ADR-0005 results note, tests, `make check`.
