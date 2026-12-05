# ADR-0011: Keep the stockout_fixer persona although its FVA is negative

- Status: accepted (owner decision 2026-12-05)
- Date: 2026-12-05

## Context
The design doc ("Synthetic planners") expects three personas: a Christmas booster that hurts
accuracy, a planner who corrects SKUs with a recent stockout-like drop and **helps**, and a
random tweaker who is neutral. WP4 implemented the fixer with information known at the cycle's
as_of only: a SKU is flagged when its last known week sold <= 0.3 x the mean of the 8 weeks
before it (prior mean >= 20 units/week); the override closes 50% of the gap between the forecast
and that prior mean (capped at +50%, skipped below +1%).

Measured on the track-A store (12 cycles, 48 overrides per planner), with the FVA rule set by
the owner: a target week without a SOLD row counts as 0 units, so every override is scored.
FVA = MAE(model) - MAE(model x (1 + delta_pct)); positive = the override helped.

| Planner | n | MAE model | MAE final | FVA |
| --- | --- | --- | --- | --- |
| christmas_booster | 48 | 51.61 | 56.70 | -5.09 |
| stockout_fixer | 48 | 46.14 | 50.49 | -4.35 |
| random_tweaker | 48 | 66.70 | 68.19 | -1.49 |

(Scratch numbers printed by `ft build --step simulation`; the reported FVA comes from WP5's
`make eval`.)

## What was tried
A sweep over every forecast that each rule flags (not only the 48 sampled), all 12 cycles,
each horizon separately (h = 1..4), missing SOLD = 0. Drop definitions x correction size
(share of the gap to the prior mean closed, cap +50%):

| Drop definition | Flagged per horizon | Actual / forecast | FVA, 25% | FVA, 50% | FVA, 100% |
| --- | --- | --- | --- | --- | --- |
| last <= 0.3 x prior, prior >= 20 | 455 | 1.04-1.19 | -1.9 to -2.6 | -4.0 to -4.5 | -6.3 to -6.7 |
| last = 0, prior >= 20 | 65 | 0.85-1.74 | -1.8 to -2.6 | -3.3 to -4.7 | -5.0 to -7.4 |
| last = 0, prior >= 50 | 32 | 0.97-2.16 | -2.6 to -3.7 | -4.8 to -7.1 | -7.8 to -11.1 |
| last <= 0.1 x prior, prior >= 50 | 93 | 1.00-1.24 | -4.1 to -6.7 | -6.6 to -9.6 | -8.9 to -13.2 |

(Ranges are over the four horizons; "actual / forecast" is sum of actuals over sum of model
forecasts. Script: scratch `wp4_stockout.py`, not part of the repo.)

All 48 cells are negative. No rule that only uses data known at as_of helped.

## Why it hurts on this data
- Drops do not rebound reliably. This is wholesale demand: a week near zero is often just a
  week without a large order, not a stockout with pent-up demand. In aggregate the flagged
  forecasts are a little low (actual / forecast mostly above 1), but a uniform upward
  correction overshoots on most of them, so MAE rises. That fits lumpy demand where a few big
  orders carry the sum.
- The model already reacts to the drop in a damped way: `rolling_12` (and `rolling_4`) keep the
  prior level in the features, so the forecast after a one-week drop is not the drop itself.
  The planner's "restore the prior level" adds information the model already has, with too
  much weight.

## Options
1. Keep the fixer as specified and report its negative FVA honestly.
2. Tune the fixer until it helps. Rejected: tuning a persona against realized actuals is
   fitting to the test outcome, and none of the as-of-only rules helped anyway.
3. Replace it with a persona that reads the future. Done as a separate, clearly labeled
   fourth persona (`informed_planner`, ADR-0008), not by changing the fixer.

## Decision
Option 1 (owner). The stockout_fixer stays exactly as implemented in WP4; its negative FVA is
reported as a finding ("a plausible correction rule does not add value on this data"). A
fourth persona, `informed_planner` (simulated, informed by future outcomes; positive FVA by
construction), provides the helping planner the FVA demo needs.

## Consequences
- FVA tables show two personas that hurt (booster, fixer), one roughly neutral (random) and
  one that helps by construction (informed). The README must not present the fixer as helpful.
- The design doc's "one corrects stockouts (helps)" is not met by the fixer; the informed
  planner fills that role, labeled as reading the future.
