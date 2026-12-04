# Progress log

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
