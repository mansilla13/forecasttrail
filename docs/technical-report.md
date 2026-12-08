# ForecastTrail: Auditable Forecasting with a Provenance Graph

Code and data: https://github.com/mansilla13/forecasttrail. Every number below is quoted from
`eval/report.md` (written by `make eval`); table rows are copied verbatim and a test checks that
(`tests/test_submission_numbers.py`). Brackets are 95% bootstrap CIs. All planning events (data
revisions, price changes, a model change, planner overrides) are **simulated** with known ground
truth; sales are real (Online Retail II, UCI, CC BY 4.0).

## Abstract

Demand planners re-forecast every week and must explain why numbers moved. ForecastTrail stores
twelve weekly planning cycles as one provenance graph in Relate by Neo4j: each forecast links to
its SHAP drivers, the data sources those drivers read, logged changes with their counterfactual
effect, and planner overrides scored by Forecast Value Added (FVA). A Cypher-only explainer names
the simulated data revision behind a material forecast change as the top cause in 0.965 of cases.
Negative controls (planted no-op changes) show its limit: 0.890 of no-op revision decoys are also
blamed. A stricter week-level lineage removes those decoys but failed its pre-registered recall
limit, so it is not the default. A graph-derived accuracy feature did not improve accuracy. We
report the graph's value as auditability, and we measure it.

## Problem

A forecast change has many possible causes: new sales, revised history, a price change, a model
change, a planner's override. They live in different systems, so "why did this move?" is usually
answered by hand, if at all. Auditable forecasting needs three things: the explanation as a path
to its evidence, a measured effect for each named cause, and a test of how often the explanation
is wrong.

## Graph model (provenance and lineage)

One graph, three layers. Business: `Product`, `Customer`, `Week`, `SOLD`. Forecast: `Cycle`,
`Forecast` (`value`, `p10`, `p90`), `REVISES` across cycles, `DRIVEN_BY` (top SHAP contributions
plus a residual). Cause: `Source`, `Change`, `Override`, `Planner`. Provenance paths:

- `Forecast-[:DRIVEN_BY]->Driver-[:COMPUTED_FROM]->Source<-[:IN_SOURCE]-Change` (source-level
  lineage);
- `Change-[:ALTERS]->Week` (week-level lineage: the input weeks a change altered, ADR-0022);
- `Change-[:MOVED {effect}]->Forecast` (the measured counterfactual effect, ADR-0023);
- `Planner-[:MADE]->Override-[:ADJUSTS]->Forecast`;
- `Forecast {kind:'cold_start'}-[:BASED_ON]->Product` (analogs).

The store is embedded (Python library, no server): a directory store while building, one
committed `.rl` file for readers, and `relate serve` when two processes write. Queries are one
parameterized Cypher file each; the MCP tools are read-only.

## Methods

- **Forecasting.** One tweedie LightGBM per planning cycle over 300 SKUs, horizon 1-4 as a
  feature, refit on data known at the cycle (rolling origin, ADR-0007).
- **Intervals.** Cycle forecasts get split-conformal p10-p90 intervals: per-horizon quantiles
  of log residuals of a calibration model fitted on earlier targets, a nominal 80% prediction
  interval for actual sales (not a confidence interval). Coverage is measured on the E1 backtest
  (share of cycle, SKU and target week with p10 <= actual <= p90; bootstrap over SKUs).
  Calibration data: each cycle's own last 8 known target weeks, all before its as_of, while
  every scored forecast targets a later week, so no scored forecast is in its calibration set.
  The calibration model is fitted without those weeks (out-of-sample residuals); the forecasting
  model is then refit on all known weeks, so the 80% is approximate and the measured coverage is
  the evidence.
  Cold-start bands
  are not conformal: they are empirical percentile multipliers from validation launches
  (ADR-0010).
- **Drivers (correlational).** Exact TreeSHAP values; the top contributions are stored on
  `DRIVEN_BY`. SHAP attributes the model's output to its inputs; it is correlational and says
  nothing on its own about which logged change caused a move.
- **Effects (counterfactual).** `MOVED` is interventional: the cycle's model refit predicts the
  same rows with the change's features reset to their pre-change values; effect =
  (forecast - counterfactual) / forecast. The refit reproduces the stored forecasts exactly.
- **Explainer.** Cypher only: walk the drivers whose SHAP moved between cycles to their source
  and the changes logged in it for that SKU and window; rank, and show each change once with its
  `MOVED` effect.
- **Negative controls.** 50 planted no-op changes per kind (a +0% price change; a revision of a
  week outside every feature window) on SKUs whose forecast moved for other reasons; plus 50
  read-week decoys that claim a week the model reads. None is applied to any data.
- **Pre-registration.** The week-level lineage arm and its pass/fail limits (S1: material top-1
  may drop at most 0.10) were fixed in ADR-0022 before rescoring; nothing was tuned afterwards.
- **FVA.** FVA = MAE(model) - MAE(model x (1 + delta)) per override, by simulated planner
  persona; positive means the override helped.
- **Cold start.** Analogs by vector search on description embeddings inside the graph, with a
  launch-price penalty, restricted to launches whose 8-week curve was complete at the time; at
  week 1 the analog curve is rescaled to the observed first week (ADR-0005, ADR-0010).

## Results

**E1, model soundness** (rolling-origin backtest, all horizons):

| Horizon | Method | WAPE | MASE | Bias | dWAPE vs seasonal naive | dWAPE vs lightgbm |
| --- | --- | --- | --- | --- | --- | --- |
| all | lightgbm | 0.650 [0.613, 0.695] | 0.816 [0.751, 0.890] | 0.003 [-0.046, 0.064] | -0.317 [-0.379, -0.261] | 0.000 [0.000, 0.000] |
| all | deployed | 0.646 [0.612, 0.686] | 0.803 [0.740, 0.873] | -0.024 [-0.071, 0.029] | -0.321 [-0.385, -0.265] | -0.004 [-0.012, 0.003] |
| all | seasonal_naive | 0.966 [0.895, 1.046] | 1.186 [1.120, 1.258] | 0.342 [0.253, 0.451] | 0.000 [0.000, 0.000] | 0.317 [0.261, 0.379] |
| all | ets | 0.644 [0.600, 0.699] | 0.793 [0.724, 0.873] | -0.007 [-0.063, 0.061] | -0.323 [-0.390, -0.262] | -0.006 [-0.028, 0.019] |
| all | croston | 0.618 [0.575, 0.669] | 0.767 [0.701, 0.841] | -0.051 [-0.106, 0.012] | -0.349 [-0.414, -0.291] | -0.032 [-0.048, -0.015] |

The model is sound but not better than Croston.

Cycle p10-p90 intervals (nominal 80% prediction interval for actual sales, not a confidence
interval): p10-p90 coverage (nominal 0.80): 0.804 [0.786, 0.821] on the `deployed` forecasts,
from 0.814 [0.796, 0.832] at horizon 1 to 0.797 [0.777, 0.816] at horizon 4: calibrated.

**E2, graph feature ablation** (`theme_momentum`; positive = the feature helps):

| Horizon | n | WAPE with | WAPE without | dWAPE [CI] |
| --- | --- | --- | --- | --- |
| all | 14400 | 0.6495 | 0.6469 | -0.0026 [-0.0145, 0.0069] |

**E3a, explanation accuracy** (material changes, |effect| > 0.05):

| Group | Stratum | Units | Pairs | Top-1 | Top-3 | Via expected driver | Median abs effect |
| --- | --- | --- | --- | --- | --- | --- | --- |
| data_revision | \|effect\| > 0.05 | 19 | 51 | 0.965 [0.912, 1.000] | 0.965 [0.912, 1.000] | 0.281 [0.123, 0.456] | 0.146 |
| price_change | \|effect\| > 0.05 | 15 | 34 | 0.422 [0.200, 0.644] | 0.422 [0.200, 0.644] | 0.422 [0.200, 0.644] | 0.124 |
| model_bump | \|effect\| > 0.05 | 296 | 717 | 0.990 [0.976, 1.000] | 1.000 [1.000, 1.000] | 1.000 [1.000, 1.000] | 0.198 |

Model-change detection is true by construction (the `base_value` row). Negative controls:

| Decoys | Stratum | Units | Pairs | False attribution top-1 | False attribution top-3 |
| --- | --- | --- | --- | --- | --- |
| decoy_price_change | all | 50 | 121 | 0.210 [0.127, 0.303] | 0.210 [0.127, 0.303] |
| decoy_data_revision | all | 50 | 119 | 0.890 [0.803, 0.960] | 0.890 [0.803, 0.960] |

**Week-level lineage, pre-registered** (old = source-level, new = week-level):

| Check | Value | Passed |
| --- | --- | --- |
| S1: data_revision material top-1 drop (old - new) <= 0.10 | 0.184 | False |
| S1: price_change material top-1 drop (old - new) <= 0.10 | 0 | True |

| Group | Stratum | Units | Pairs | Top-1 old | Top-1 new | Top-1 diff | Top-3 old | Top-3 new | Top-3 diff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| decoy_price_change | all | 50 | 121 | 0.210 [0.127, 0.303] | 0.000 [0.000, 0.000] | -0.210 [-0.303, -0.127] | 0.210 [0.127, 0.303] | 0.000 [0.000, 0.000] | -0.210 [-0.303, -0.127] |
| decoy_data_revision | all | 50 | 119 | 0.890 [0.803, 0.960] | 0.000 [0.000, 0.000] | -0.890 [-0.960, -0.803] | 0.890 [0.803, 0.960] | 0.000 [0.000, 0.000] | -0.890 [-0.960, -0.803] |
| readweek_decoy | all | 50 | 148 | 0.947 [0.907, 0.980] | 0.583 [0.477, 0.690] | -0.363 [-0.463, -0.263] | 0.947 [0.907, 0.980] | 0.583 [0.477, 0.690] | -0.363 [-0.463, -0.263] |

Lineage removes decoys that claim weeks no feature reads (by construction) but still names
read-week decoys, and its material data-revision top-1 drops from 0.965 to 0.781: it failed S1
and the source-level explainer stays the default.

**FVA by simulated planner** (positive = the override helped):

| By | Group (simulated) | n | MAE model | MAE final | FVA [CI] | Share helped | Note |
| --- | --- | --- | --- | --- | --- | --- | --- |
| planner | christmas_booster | 48 | 51.61 | 56.70 | -5.09 [-11.83, 0.91] | 0.42 |  |
| planner | stockout_fixer | 48 | 46.14 | 50.49 | -4.35 [-9.24, 0.86] | 0.25 |  |
| planner | random_tweaker | 48 | 66.70 | 68.19 | -1.49 [-6.97, 2.62] | 0.50 |  |
| planner | informed_planner | 48 | 130.24 | 64.05 | 66.19 [41.66, 96.09] | 1.00 | positive by construction (reads realized actuals) |

No persona that uses only known data helped (every CI includes 0); the informed planner reads
realized sales, so its FVA is positive by construction.

**E4, cold start** (test launches, weeks 1-8):

| Mode | Method | Launches | WAPE | 8-week total error |
| --- | --- | --- | --- | --- |
| day0 | analog | 491 | 0.988 [0.935, 1.043] | 0.822 [0.734, 0.895] |
| day0 | theme_avg | 491 | 0.974 [0.941, 1.005] | 0.829 [0.761, 0.889] |
| day0 | vector_knn | 491 | 1.058 [0.997, 1.148] | 0.899 [0.814, 0.974] |
| week1 | analog | 491 | 0.803 [0.775, 0.836] | 0.677 [0.571, 0.772] |
| week1 | theme_avg | 491 | 0.828 [0.811, 0.848] | 0.754 [0.677, 0.827] |
| week1 | vector_knn | 491 | 0.810 [0.786, 0.836] | 0.720 [0.626, 0.810] |

Paired (baseline minus analog; positive = the analog is more accurate):

| Mode | Method | Weeks 2-8 WAPE | WAPE minus analog | 8-week total error minus analog | Weeks 2-8 WAPE minus analog | p10-p90 coverage (nominal 0.80) |
| --- | --- | --- | --- | --- | --- | --- |
| day0 | analog | 0.894 [0.844, 0.946] | - | - | - | 0.94 |
| day0 | theme_avg | 0.898 [0.872, 0.926] | -0.014 [-0.065, 0.028] | 0.007 [-0.046, 0.057] | 0.004 [-0.044, 0.048] | - |
| day0 | vector_knn | 0.954 [0.900, 1.020] | 0.070 [0.017, 0.147] | 0.077 [0.021, 0.155] | 0.060 [0.013, 0.111] | - |
| week1 | analog | 0.803 [0.775, 0.836] | - | - | - | 0.95 |
| week1 | theme_avg | 0.828 [0.811, 0.848] | 0.025 [-0.004, 0.052] | 0.077 [0.040, 0.125] | 0.025 [-0.004, 0.052] | - |
| week1 | vector_knn | 0.810 [0.786, 0.836] | 0.007 [-0.015, 0.028] | 0.043 [0.017, 0.073] | 0.007 [-0.015, 0.028] | - |

The launch-price penalty beats vector-only search at day 0; at week 1, analogs beat both
baselines on 8-week total error. The theme (graph) bonus got zero weight in tuning.

## Limitations

- **No real change log yet.** Changes are generated by the simulation; there is no loader for a
  real change log (docs/adapting.md).
- **No future weeks.** Forecasts are stored only for weeks inside the data; forecasting past the
  last week needs `Week` nodes created ahead of time.
- **FVA on future weeks.** FVA counts a week without sales as zero sales, right for history but
  wrong for overrides on weeks not yet sold.
- **Cold-start bands over-cover.** Cold-start bands are measured on test launches and
  over-cover (0.94 at day 0, 0.95 at week 1, nominal 0.80): they
  are conservative, not calibrated.
- **The change log bounds the explanation.** Lineage can check that a change touches what the
  model reads, not that the data really changed.

## Reproducibility

`make setup && make demo` answers three planner questions from the committed store with no LLM
and no API key: 46 s from `git clone` to first output on a clean clone (empty uv cache).
`make data && make build && make eval` rebuilds the graph and rewrites `eval/report.md`;
`make export` writes the committed `.rl`; `make check` runs lint, types and tests;
`make report-pdf` renders this report to PDF. Decisions are in `docs/adr/`.
