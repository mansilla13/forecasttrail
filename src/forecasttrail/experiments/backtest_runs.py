"""Backtest runs shared by E1 and E2 within one `ft eval` process (no store writes).

E1 needs the full LightGBM model, E2 needs it with and without the ablated feature; caching by
(store, dropped features) means `ft eval` fits each arm once. The theme_momentum query results
are cached per origin as in the cycles step.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd

from forecasttrail.forecast.backtest import BacktestInputs, load_inputs, model_backtest
from forecasttrail.steps import EvalContext

_RUNS: dict[tuple[Path, tuple[str, ...]], pd.DataFrame] = {}
_TM: dict[Path, dict[date, pd.DataFrame]] = {}
_INPUTS: dict[Path, BacktestInputs] = {}


def inputs(ctx: EvalContext) -> BacktestInputs:
    if ctx.store not in _INPUTS:
        _INPUTS[ctx.store] = load_inputs(ctx.cfg)
    return _INPUTS[ctx.store]


def lightgbm(ctx: EvalContext, drop: tuple[str, ...] = ()) -> pd.DataFrame:
    """Cached `model_backtest` for this store (and dropped features)."""
    key = (ctx.store, drop)
    if key not in _RUNS:
        with ctx.read_store() as conn:
            _RUNS[key] = model_backtest(
                conn, ctx.cfg, inputs(ctx), drop, _TM.setdefault(ctx.store, {})
            )
    return _RUNS[key]


def tm_cache(ctx: EvalContext) -> dict[date, pd.DataFrame]:
    """The shared theme_momentum cache (origin -> rows) for this store."""
    return _TM.setdefault(ctx.store, {})
