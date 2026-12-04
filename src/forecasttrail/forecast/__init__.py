"""WP3 - Planning cycles: features, LightGBM, quantiles, SHAP, graph writes.

Invariants (each has a test):
- No feature uses data after the cycle's as_of date (leakage test).
- For every forecast: cycle.base_value + sum(DRIVEN_BY.shap incl. OTHER) == log prediction (1e-6).
- Re-running with the same seed writes identical forecasts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd
import relate


@dataclass(frozen=True)
class Cycle:
    id: str  # ISO week, e.g. "2011-W30"
    as_of: date  # last date of data visible to this cycle
    model_version: str


def build_features(sales: pd.DataFrame, graph_features: pd.DataFrame, cycle: Cycle) -> pd.DataFrame:
    """Lags, rolling means, calendar, price and graph features as known at cycle.as_of."""
    raise NotImplementedError("WP3")


def run_cycle(conn: relate.Connection, cycle: Cycle) -> int:
    """Train, forecast horizons 1-4, compute SHAP top-k + OTHER, write to the graph.

    Returns the number of Forecast nodes written.
    """
    raise NotImplementedError("WP3")
