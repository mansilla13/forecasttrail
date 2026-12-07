# Explanation evidence progress (MOVED, ADR-0023)

Worktree `../ft-moved`, branch `moved-effect` (ede9cd9: WP5.3 + WP7b + E4 follow-ups on main
63a8efd), store `FT_STORE=stores/tmp/moved`. Owner request 2026-12-07 (docs/plan.md "WP5.3":
done right after WP7b because lineage failed S1/S2). Log, newest milestone last.

## Plan

1. ADR-0023 (MOVED edge, ADR-0020 effect scale, where it is written, explain output shape).
2. `load/moved` + `sim/moved`; the simulation step computes `counterfactual.change_effects`
   (E3a's code, not reimplemented) and writes the nonzero effects.
3. Both explainers return `{description, effect}` items; tool `change_effects`, MCP, `ft explain`,
   `make demo` print "moved this forecast ×r"; viewer JSON `evidence` + MOVED edges.
4. Leakage test covers MOVED; plan §3 + design.md rows; goldens; store tests; G0 (E3a CSVs).

## Milestones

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
