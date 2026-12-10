"""Weekly forecasts with a likely low-high range and the factors that drove each one.

The model is LightGBM and the factors come from SHAP. Open `cycles.py` first (one planning cycle
end to end); `model.py` holds the model itself.

WP3 - Planning cycles: features, LightGBM, quantiles, SHAP, graph writes.

Invariants (each has a test in tests/test_forecast.py):
- No feature uses data after the cycle's as_of date (leakage test).
- For every forecast: cycle.base_value + sum(DRIVEN_BY.shap incl. OTHER) == log prediction (1e-6).
- Re-running with the same seed writes identical forecasts.

Modules: calendar (cycle ids and dates), features (pure feature panel), model (LightGBM tweedie,
split-conformal p10/p90, TreeSHAP top-k + OTHER), cycles (inputs, run_cycle, graph writes and
checks), step (`ft build --step cycles`). Decisions: ADR-0007.
"""

from __future__ import annotations

from forecasttrail.forecast.calendar import Cycle, planning_cycles
from forecasttrail.forecast.cycles import run_cycle
from forecasttrail.forecast.features import build_features

__all__ = ["Cycle", "build_features", "planning_cycles", "run_cycle"]
