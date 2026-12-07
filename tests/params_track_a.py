"""EXPLAIN parameters for the Track A queries (WP3: queries/load/{sources,drivers,cycles,
forecasts,driven_by,revises}, queries/forecast/*, queries/features/theme_momentum; WP4:
queries/load/{changes,change_affects,planners,overrides}, queries/sim/*).

Merged with the other tests/params_*.py by tests/query_params.py (shared keys must agree).
"""

from __future__ import annotations

from datetime import date
from typing import Any

PARAMS: dict[str, Any] = {
    "skus": ["A", "B"],
    "weeks": 4,
    "theme": "CHRISTMAS",
    "ids": ["A:2011-W30:2011-W31"],
    "rows": [
        {
            "sources": ["sales_history"],
            "as_of": date(2011, 7, 24),
            "model_version": "lgbm-tweedie-v1",
            "base_value": 2.0,
            "cycle": "2011-W30",
            "target_week": "2011-W31",
            "horizon": 1,
            "kind": "statistical",
            "value": 1.0,
            "p10": 0.5,
            "p90": 2.0,
            "driver": "lag_1",
            "shap": 0.1,
            "feature_value": 1.0,
            "rank": 1,
            "previous_id": "A:2011-W29:2011-W31",
            "delta": 0.1,
            "drivers": ["lag_1", "OTHER"],
            "source": "sales_history",
            "magnitude": 0.5,
            "persona": "simulated: test",
            "planner": "random_tweaker",
            "forecast_id": "A:2011-W30:2011-W31",
            "delta_pct": 0.1,
            "reason": "Simulated: test",
        }
    ],
}
