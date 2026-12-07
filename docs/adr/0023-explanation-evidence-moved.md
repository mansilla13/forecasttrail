# ADR-0023: Explanation evidence: stored counterfactual effects on MOVED edges

- Status: proposed (owner request 2026-12-07, docs/plan.md "WP5.3"; done right after WP7b
  because the week-level lineage of ADR-0022 failed S1/S2)
- Date: 2026-12-07

## Context
The explainer (`explain/change` v1, ADR-0016; `explain/change_lineage` v2, ADR-0022) names the
logged changes behind a forecast revision, but not how much each one moved that forecast. The
owner asked that, for each change the explainer names, the explain output shows the change's
counterfactual effect on that forecast, precomputed at build time and stored on the graph so that
explain stays a single fast read. E3a already computes exactly this effect (ADR-0020,
`forecast/counterfactual.py`), but only inside `ft eval`, for its scored pairs.

## Options
1. Recompute the counterfactual at explain time: a model refit per call (seconds), no.
2. Store the effect as a property of the Change: one number per change hides the per-forecast
   (per-horizon) differences, and a model bump moves every forecast differently.
3. Store one edge per (change, forecast) with the effect: chosen.

## Decision
- **Edge:** `(Change)-[:MOVED {effect}]->(Forecast)`, from an injected change to each statistical
  forecast of its booking cycle that it moved. Loaded with `queries/load/moved.cypher` (rows: id,
  forecast, effect), read back with `queries/sim/moved.cypher`.
- **Effect definition and scale:** exactly ADR-0020's, computed by the same code
  (`counterfactual.change_effects`, not reimplemented): the cycle-c model is refit with the
  cycles-step recipe and must reproduce the stored forecasts of c within
  `eval.e3a_refit_tolerance` (else the build fails, `RefitError`); data_revision / price_change:
  the same booster predicts the rows rebuilt without the changes booked at c; model_bump: a model
  with the pre-bump settings fitted on the same rows. `effect = (value - value_cf) / value`, the
  same scale as E3a's `effect` column (eval/results/e3a_cases.csv). Readers show it as the ratio
  `value / value_cf = 1 / (1 - effect)` ("moved this forecast ×1.18").
- **Sparsity:** an edge only where `effect != 0` (exactly). A forecast the change could not reach
  (e.g. a horizon whose features read no revised week) has a counterfactual identical to the
  stored value and gets no edge; explain prints a missing edge as "no measurable effect".
- **Where:** at the end of the simulation step, after it writes the Change nodes (the cycles step
  has written the forecasts). The simulation step deletes and rewrites every injected Change, so
  its MOVED edges are always rewritten with it. Decoys (E3a scratch stores only) never get MOVED.
- **Explain output:** both explainer queries keep their columns (plan §3); each `changes` item
  is now a map `{description, effect, effect_cycle, joint_with}`. `effect` comes from MOVED to
  the forecast of the same SKU and target week in the change's booking cycle
  (`$sku:ch.cycle:$week`), and `effect_cycle` names that cycle. For the transition E3a scores
  (c2 = the booking cycle) that forecast is the explained forecast f2 itself. In a window wider
  than one cycle (e.g. 15056BL, week 2011-W33, W30 -> W32, revision booked at W31) it is the
  earlier forecast where the change entered; ADR-0020 defines no effect on later cycles.
- **Label:** the effect is called "this forecast" only when `effect_cycle` = c2, else "the
  <effect_cycle> forecast (where the change entered)". The label is applied by
  `agent.demo.effect_text` (`ft explain` and `make demo`) and by the viewer (`evidence`
  `effect_cycle` / `on_displayed_forecast`, viewer/app.js `effectText`). The tool
  (`DriverChange.change_effects` + `change_effect_cycles` + `change_effects_joint_with`, so MCP
  and the agent too) returns the cycle and documents the same rule.
- **Joint effects:** ADR-0020's counterfactual removes every non-bump change booked at the cycle,
  so if a SKU had several non-bump changes in one cycle, each would show their joint effect.
  The current plan books at most one per SKU and cycle (ADR-0008), so this does not happen
  today; as a small guard the queries return `joint_with` (the number of other non-bump changes
  of the SKU booked in that cycle; always 0 for the model_bump, whose counterfactual is separate),
  and the text then adds "together with N other change(s) booked in that cycle".
- **Leakage:** MOVED and `effect` are explanation-time facts; no `features/` or `forecast/` query
  reads them (tested with ALTERS, tests/test_lineage.py). `effect` is read by the explain queries,
  so it is not on the `[export] drop_properties` list and the lean export keeps it.

## Consequences
- The build gains E3a's refits (one refit per cycle with a booked change, two feature builds,
  one pre-bump fit; measured in docs/progress-moved.md) and the MOVED edges (counts in the same
  file).
- E3a's scoring and committed CSVs are unchanged: the explainer ranks causes by description as
  before (G0 of ADR-0022).
- Consumers of the `changes` column must read `description` from the item maps
  (`forecasttrail.explain.change_items`).

## Future work
- The effect of each change on the explained forecast itself in a window wider than one cycle
  (its counterfactual on every later cycle's forecast, not only the booking cycle's) would need a
  counterfactual refit per change and per later cycle. It is not done now because of the build
  cost (the booking-cycle refits alone add ~93 s to `ft build`); the explainer labels the effect
  with the cycle it refers to instead.
