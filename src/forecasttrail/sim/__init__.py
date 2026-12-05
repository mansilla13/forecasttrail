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


CHANGE_COLUMNS = ("id", "cycle", "sku", "kind", "magnitude", "expected_driver", "description")


def no_changes() -> pd.DataFrame:
    """An empty changes frame (the columns of `plan_changes`)."""
    return pd.DataFrame({c: pd.Series(dtype="object") for c in CHANGE_COLUMNS})


def apply_changes(
    sales: pd.DataFrame, prices: pd.DataFrame, changes: pd.DataFrame, cycle: str
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (sales, prices) as known at `cycle`, with that cycle's changes applied.

    WP3 calls this where a cycle's inputs are assembled. Only the empty-frame pass-through is
    implemented (inputs returned unchanged); WP4 implements non-empty changes.
    """
    if changes.empty:
        return sales, prices
    raise NotImplementedError("WP4")


def persona_overrides(forecasts: pd.DataFrame, cycle: str, seed: int) -> pd.DataFrame:
    """Columns: id, planner, sku, target_week, delta_pct, reason."""
    raise NotImplementedError("WP4")
