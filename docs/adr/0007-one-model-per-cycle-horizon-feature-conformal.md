# ADR-0007: One model per cycle with horizon as a feature; split-conformal p10/p90; lineage

- Status: accepted
- Date: 2026-12-04

## Context
WP3 day-2 decisions (design doc "Forecast model", plan WP3): direct strategy (one model per
horizon vs horizon as a feature) and quantiles (two quantile models vs conformal residuals).
The schema stores one SHAP base value per cycle (`Cycle.base_value`) and requires
`base_value + sum(DRIVEN_BY.shap incl. OTHER) == log(prediction)` for every forecast. Open
points from the plan §3 contract: the target-week convention and whether `OTHER` gets lineage.

## Options
1. One LightGBM model per horizon: 4 SHAP base values per cycle; `Cycle.base_value` could not
   hold them (it would need `Forecast.base_value` or a per-horizon map), breaking the contract.
2. One global model per cycle with `horizon` as a feature: one base value per cycle.
Quantiles: (a) two extra LightGBM quantile models (3 fits per cycle, quantile crossing to fix);
(b) split conformal (2 fits per cycle).

## Decision
- **Option 2.** One tweedie LightGBM per cycle over all 300 SKUs, horizon 1-4 as a feature, raw
  LightGBM (no mlforecast) so TreeSHAP comes from `pred_contrib=True` on the raw (log) score.
  The base value is identical for every row of a model (checked; spread must be <= 1e-12) and is
  written to `Cycle.base_value`. The contract is unchanged.
- **Split conformal (b)** (80% intervals, measured coverage 0.804 on the E1 backtest; see
  "Measured" below). A calibration model is fitted on targets up to as_of -
  `conformal_weeks` (8); the per-horizon 10%/90% quantiles of `log1p(y) - log1p(yhat)` on the
  later targets known at as_of widen the final forecast: `p = expm1(log1p(value) + q)`, p10
  clipped at 0, and `p10 <= value <= p90` enforced. Measured coverage of [p10, p90] over all
  14,400 real forecasts: 0.80 per horizon (nominal 0.80).
- **Target week.** `Cycle.as_of` = Sunday before the cycle week; the cycle week is in progress,
  so horizon h targets cycle week + h (plan §3, fixture). The forecast origin is the last
  complete week L = cycle week - 1, so the lead from the last known week is h + 1; training rows
  use the same lead (target = L + h + 1) for every origin whose target is known at as_of.
- **Lineage.** `OTHER` has no `COMPUTED_FROM` (plan §3 unchanged): it is a sum of several
  features with different sources, so any single source would be a false attribution. The
  `horizon` driver is `COMPUTED_FROM` `model` (a property of the forecast set-up), so a
  `model_bump` has a driver path to its source without giving OTHER a fake lineage. A model bump
  also moves `Cycle.base_value`/`model_version`, which WP5 can read directly.

## Consequences
- Exact additivity with a single per-cycle base (real build max error 2.9e-14).
- Every REVISES pair differs in horizon by one, so the `horizon` driver has a systematic
  shap delta in every revision; it points at `model` and only matches a Change when a
  `model_bump` is logged in the window (WP5/E3 should be aware).
- Conformal intervals are per horizon, not per SKU: wide for small sellers, narrow for big ones
  only through the multiplicative log1p scale.

## Measured (2026-12-08)
The build-time 0.80 above stays. Test-period coverage on the E1 backtest (`ft eval e1`, the
stored `deployed` forecasts: 12 cycles x 300 SKUs x horizons 1-4, bootstrap over SKUs as in
ADR-0018): p10-p90 coverage 0.804 [0.786, 0.821] against the nominal 0.80 (per horizon 0.814,
0.801, 0.805, 0.797), reported in `eval/report.md`. Inside [0.75, 0.85]: no limitation needed.
