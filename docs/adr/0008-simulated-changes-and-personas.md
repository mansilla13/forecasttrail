# ADR-0008: Simulated changes and planner personas (WP4)

- Status: accepted
- Date: 2026-12-05

## Context
WP4 injects synthetic planning events whose ground truth the explanations (WP5, E3) and FVA are
scored against (design doc "Injected changes", "Synthetic planners"). The design doc leaves open
how changes persist across cycles, how a model_bump is linked to products, what "Christmas-themed"
means for a forecast set that has almost no Christmas-tagged SKU, and (WP3 review note 3) whether
`christmas_weeks` was read off 2011 data.

## Decision
- **Plan.** `sim.plan_changes(skus, cycles, sim, sales=)` (seed `simulation.seed`) is pure and
  deterministic; the cycles step calls it and applies it, the simulation step calls it again
  and writes it. A cycle's picks only depend on cycles up to it (sequential draws). SKUs are
  distinct within a cycle and not reused across cycles while the pool allows (48 of 300), so
  each SKU has at most one cause. A data_revision only picks a SKU that sold in every revised
  week (+x% of 0 changes nothing). Extra columns beyond the contract: `weeks` (revised weeks,
  data_revision only) and `injected` (always true). `expected_driver` for data_revision is
  `lag_1|rolling_4` (either counts); it is kept out of the graph (ground truth only in the CSV,
  so the agent cannot read the answer).
- **Persistence.** A data_revision booked at cycle c multiplies the last 1-3 weeks known at c
  (rounded to units) and stays in the history of every later cycle. A price_change booked at c
  multiplies the price of every week >= the last known week of c (the price feature at c's
  origin is the new list price). SOLD in the graph keeps the original actuals (accuracy and FVA
  are scored against them). A model_bump (cycle number `model_bump_cycle`, 1-based) changes
  hyper-parameters only (`model_bump_params`, restricted to n_estimators, learning_rate,
  num_leaves, min_child_samples, tweedie_variance_power so the Driver set stays fixed) and
  `Cycle.model_version` to `lgbm-tweedie-v<model_bump_version>`; it **persists** in later
  cycles (a model upgrade is not rolled back, and a silent revert would be an unlogged change).
- **model_bump AFFECTS every forecast-set product** (300 edges). WP5's `explain/change` matches a
  Change to a forecast via `AFFECTS` and `IN_SOURCE`; with no AFFECTS the bump could never be
  found. Its `IN_SOURCE` is `model` (reached through the `horizon` driver, ADR-0007).
- **theme_momentum stays on graph SOLD** (WP3 review note 4): a data revision does not reach
  the theme_momentum of the revised SKU's siblings. Accepted: the revised SKU's own lags and
  rolling means carry the signal (the expected drivers), and keeping siblings unaffected keeps
  the ground truth clean (a revision would otherwise move other SKUs' forecasts with no AFFECTS
  edge to explain them). The leakage test still holds (tests/test_sim.py).
- **Personas** (Planner nodes, `persona` starts "simulated", `simulated = true`):
  `christmas_booster` (+20% on Christmas-themed lines), `stockout_fixer` (SKUs whose last known
  week sold <= 0.3 x the mean of the 8 weeks before it, prior mean >= 20 units: delta = 0.5 x
  (prior / forecast - 1), capped at +50%, skipped when the forecast is already at the prior
  level), `random_tweaker` (+-10%), and `informed_planner` (below). Each picks up to 4
  forecasts per cycle (any horizon; seeded by seed and cycle; never one another planner
  took): <= 192 overrides. Override id
  `ovr:<planner>:<forecast id>`, `delta_pct` a fraction, `reason` one constant per persona (FVA
  groups by it), `simulated = true` (track C's real overrides do not carry it).
- **Fourth persona (owner decision, fix round):** `informed_planner`, persona "simulated,
  informed by future outcomes; positive FVA by construction". It overrides only forecasts whose
  target-week actual (missing SOLD = 0) >= (1 + informed_threshold) x the forecast and moves
  them informed_fraction of the way toward the actual, times seeded lognormal noise
  (informed_noise). It draws last from the same per-cycle stream, so the three design personas'
  overrides are unchanged by its addition. Same id format, delta_pct, MADE, ADJUSTS. The
  stockout fixer is kept as is (negative FVA, ADR-0011).
- **Christmas-themed lines.** Only 1 of the 300 forecast-set SKUs has the CHRISTMAS theme (the
  >= 80-weeks rule drops seasonal items). Christmas lines = CHRISTMAS-themed SKUs plus seasonal
  sellers: mean weekly units in `christmas_weeks` >= 2.0 x the mean over the whole year, in the
  calendar year before the first cycle (2010; no leakage).
- **christmas_weeks = [39, 48]** re-derived from 2010 only (`forecast.features.elevated_season`,
  tested against settings): forecast-set units per ISO week of 2010, centred 5-week mean /
  2010 median; elevated = above every level of ISO weeks 1-26 (max 1.16); the longest run of
  elevated weeks is 39-48. (Was [38, 50].)
- **Replace-safe writes.** The cycles step MERGEs on ids; DRIVEN_BY edges to drivers that left
  a forecast's top-k are deleted (`forecast/clear_stale_driven_by`) in a transaction of their
  own before `load/driven_by` (DELETE + MERGE of the same edges in one transaction cost ~140 s
  per cycle in relate-db 1.5.0; split: 0.4 s). A rerun rewrites in place. The simulation step deletes simulated Change/Override nodes
  (`sim/clear_changes`, `sim/clear_overrides`) and rewrites them.

## Consequences
- Rerunning `ft build --step cycles` then `--step simulation` with the same seed reproduces the
  graph and `data/ground_truth/{changes,overrides}.csv` byte for byte (tested).
- Changing the plan settings requires rebuilding both steps (the cycles step applies the plan).
- Persona effects are measured, not assumed. Scratch measurement on the real store with the
  owner FVA rule (missing SOLD = 0 units): booster -5.09, random -1.49, **fixer -4.35: the
  stockout fixer hurts**, informed_planner +66.19 (by construction). A sweep of as-of-only
  rules (last week <= 0.3x / 0.1x / = 0 of the 8-week mean, prior >= 20 / 50 units, correction 25% / 50% / 100% of the gap, every
  horizon) hurt MAE in every case: drops in this wholesale data do not rebound reliably and the
  model already carries rolling_12. A persona that helps needs information the model lacks:
  the owner added `informed_planner` (above) and kept the fixer (ADR-0011).
