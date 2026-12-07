# WP5 progress (explain + FVA queries, E1, E2, E3a, FVA) - to be folded into docs/progress.md

Store: `FT_STORE=stores/tmp/track-a` (base + 12 cycles + simulation: 49 changes, 4 planners,
192 overrides). Branch main, not committed.

## Milestone 1 (2026-12-07): queries final (DRAFT removed)

- `fva/by_planner`: owner rule, a target week without SOLD counts as 0 units
  (`(f)-[:TARGETS]->(w)`, `OPTIONAL MATCH (p)-[s:SOLD]->(w)`, `coalesce(s.qty, 0)`). All 192
  overrides counted, 48 per planner (17 of them have no SOLD row: 1 booster, 5 fixer, 3 random,
  0 informed). Ties broken by `ORDER BY fva, planner, reason`. Columns unchanged.
- `explain/history`: `kind: 'statistical'` filter; anchored on `(:Product {sku})<-[:FOR]-` (the
  `Forecast(sku)` index seek touched all 14,400 forecasts). Columns unchanged.
- `explain/change` (columns unchanged; row semantics extended, ADR-0016):
  - drivers ranked over the union of both forecasts' stored drivers (a driver that left the
    top-5 counts 0 there; the draft only looked at f2's drivers);
  - `horizon` excluded (systematic: every REVISES pair differs in horizon, ADR-0007);
  - plus one `base_value` row (Cycle.base_value delta, source `model`): with the driver deltas it
    completes the log-value decomposition, and it is the path by which a `model_bump` is found
    (base value 4.091 at W34 -> 3.994 at W35; other cycle-to-cycle moves are <= 0.006);
  - `source` comes from `COMPUTED_FROM` even when no Change exists (track C gap);
  - changes: `c1 < Change.cycle <= c2`, AFFECTS `$sku`; OTHER has no lineage, never attributed;
  - anchored on `Forecast.id = sku:c2:week` (plan §3 id contract) and `UNWIND [f1, f2]`
    (the first draft's `WHERE f = f1 OR f = f2` scanned 86k db hits).

PROFILE on stores/tmp/track-a (sum of `actual.db_hits` over the plan tree; one run, warm):

| Query | Params | db hits | execute ms |
| --- | --- | --- | --- |
| explain/history | 22079, 2011-W36 | 49 | 0.3 |
| explain/change | 22079, 2011-W32, W30 -> W31 | 149 | 10.2 |
| explain/change | 22079, 2011-W36, W34 -> W35 | 749 | 8.7 |
| fva/by_planner | - | 15,845 | 5.2 |

Rejected variants: history via `Forecast(sku)` index 14,400 hits / 15 ms; fva with
`WHERE w.iso = f.target_week` on the SOLD expand 20,684 hits / 8 ms; explain/change with
`f = f1 OR f = f2` 86,548 hits / 75 ms.

## Milestone 2 (2026-12-07): explainer, E3a, FVA

- `src/forecasttrail/explain.py`: Cypher-only explainer (rank_causes over explain/change rows,
  each change once at its largest row; silent = no cause). `experiments/stats.py`: seeded
  bootstrap helpers (unit resampling as count matrices).
- `experiments/e3a.py` (`ft eval e3a`, 20.6 s wall, 2,032 explain/change calls at 8.9 ms):
  results in eval/results/e3a.csv, every scored pair in e3a_cases.csv. Organic false
  attribution is 0 by construction of the query (changes must AFFECT the SKU inside the window);
  the 1,000-pair sample confirms it on the store.
- `experiments/fva.py` (`ft eval fva`, 2.0 s): fva/by_planner point estimates regrouped per
  planner and per reason (agent `regroup_fva`), CIs from per-override errors (sim/overrides +
  sim/statistical_forecasts, same missing-SOLD rule; run-time check that they reproduce the query
  to 1e-9). No new query needed.
- `[eval]` section in config/settings.toml (+ `EvalCfg` in config.py).

## Milestone 3 (2026-12-07): E1, E2, report

- `forecast/backtest.py` (clean-history rolling-origin backtest, statsforecast baselines; no
  store writes), `experiments/backtest_runs.py` (per-process cache so E2 reuses E1's arm),
  `experiments/e1.py`, `experiments/e2.py`, `experiments/report.py` (report sections rendered
  from the CSVs; `steps.write_report` appends them, index table kept). statsforecast 2.1.1 was
  already a dependency (pyproject `statsforecast>=2.0`); nothing added.
- `ft eval e1 e2 e3a fva` on track-a: 2 min 13 s wall (E1 ~100 s: 79.5 s LightGBM backtest, of
  which most is building features + theme_momentum queries, 18.8 s baselines; E2 10.3 s for the
  12 ablation refits; E3a ~20 s; FVA 2 s). E4 was not rerun (its CSVs are kept; it needs the
  track-B analogs).
- explain/change: a change is listed only on a driver whose input moved (feature_value differs,
  or unknown on one side). With "unknown = not moved" price recall fell to 0.08 (price usually
  enters the top-5 only after the change), so unknown counts as moved; `sku_age`/`lag_52` still
  carry some revisions when they enter the top-5 (coincidental source match). E3a reports
  "via expected driver" (WP4 ground truth) next to top-1/top-3 for that reason.

## Milestone 4 (2026-12-07): goldens, tests, ADRs

- Goldens: `queries/golden/explain_history_22079_W36.json`, `explain_change_{revision_15056BL,
  price_85123A,bump_22079,organic_20961}.json`, `fva_by_planner.json` (format of sim_*.json:
  query, params, total, rows; floats 6 decimals; trailing newline). Writer `tests/goldens_wp5.py`
  (`FT_STORE=stores/tmp/track-a uv run python -m tests.goldens_wp5`).
- Tests: `tests/test_wp5.py` (goldens, explainer on the fixture graph incl. horizon exclusion,
  model change via base_value, moved-input rule, organic pair with no model attribution on the
  fixture and on the store, E3a scoring on a synthetic ground truth, organic false attribution,
  bootstrap, ablation table, registration, report rendering); `tests/test_fixture_graph.py`
  (explain/change rows incl. base_value, source without change, FVA missing-SOLD test);
  `tests/test_agent_tools.py` and the replay fixture `tests/fixtures/replay/fixture_planner.json`
  updated for the base_value row.
- ADR-0016 (explain/change attribution), ADR-0017 (E3a scoring), ADR-0018 (backtest protocol and
  bootstrap units).
- To fold into docs/plan.md §3 (not edited here): explain/change row semantics (3 drivers without
  horizon + base_value row); columns of all three queries unchanged.

## Done (2026-12-07)

- Final `ft eval e1 e2 e3a fva` on track-a: 2 min 19 s wall (E1 LightGBM 89 s + baselines 17 s,
  E2 9 s, E3a 19 s at 9.3 ms per explain/change call, FVA ~2 s); e3a.csv identical byte for
  byte across two runs. `eval/report.md` has E1, E2, E3a, FVA (with CIs) and an E4 section from
  the existing e4.csv. A full `ft eval` (incl. E4) was not run in WP5.
- `FT_STORE=stores/tmp/track-a make check`: ruff + pyright clean, 433 passed, 1 skipped (analog
  cold-start counts: no analogs step on track-a), 2 deselected, 44 s.
