"""WP4 - Synthetic planning events: injected changes and planner personas.

Everything here is SIMULATED and must be labeled as such in the README and in the graph
(Change.injected = true, Planner.persona). Seeded via settings.simulation.seed.
"""

from __future__ import annotations

from typing import Literal

import pandas as pd

ChangeKind = Literal["data_revision", "price_change", "model_bump"]


def plan_changes(skus: list[str], cycles: list[str], seed: int) -> pd.DataFrame:
    """Columns: id, cycle, sku, kind, magnitude, expected_driver, description."""
    raise NotImplementedError("WP4")


def apply_changes(sales: pd.DataFrame, prices: pd.DataFrame, changes: pd.DataFrame, cycle: str):
    """Return (sales, prices) as known at `cycle`, with that cycle's changes applied."""
    raise NotImplementedError("WP4")


def persona_overrides(forecasts: pd.DataFrame, cycle: str, seed: int) -> pd.DataFrame:
    """Columns: id, planner, sku, target_week, delta_pct, reason."""
    raise NotImplementedError("WP4")
