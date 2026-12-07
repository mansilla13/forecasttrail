"""Week-level change lineage (ADR-0022): which input weeks each change altered, by a diff.

Kept out of `forecasttrail.sim` (which `forecast.cycles` imports) to avoid an import cycle with
`forecast.features`, whose matrix builders it shares.
"""

from __future__ import annotations

from typing import Any, cast

import numpy as np
import pandas as pd

from forecasttrail.forecast.calendar import iso_week
from forecasttrail.forecast.features import InputMatrices, input_matrices
from forecasttrail.sim import _booked, apply_changes, apply_specs, change_specs, last_known_week

ALTERS_COLUMNS = ("id", "sku", "week", "input", "delta")


def _diff(
    cid: str, sku_of_change: str, with_: InputMatrices, without: InputMatrices
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    isos = [iso_week(t.date()) for t in cast(list[pd.Timestamp], with_.weeks.tolist())]
    for name, a, b in (("qty", with_.qty, without.qty), ("price", with_.price, without.price)):
        nan_a, nan_b = np.isnan(a), np.isnan(b)
        if (nan_a != nan_b).any():
            raise ValueError(f"{cid} changes which weeks are known ({name}); not a lineage diff")
        d = np.where(nan_a, 0.0, a - b)
        for i, j in zip(*np.nonzero(d), strict=True):
            rows.append({"id": cid, "sku": with_.skus[int(i)], "week": isos[int(j)],
                         "input": name, "delta": float(d[i, j]),
                         "own_sku": with_.skus[int(i)] == sku_of_change})  # fmt: skip
    return rows


def change_alters(  # noqa: PLR0917
    sales: pd.DataFrame,
    prices: pd.DataFrame,
    changes: pd.DataFrame,
    cycle: str,
    skus: list[str],
    decoys: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """ALTERS rows (ADR-0022): the input weeks each change altered, by a diff.

    The sku x week input matrices of `build_features` (features.input_matrices), as known at
    `cycle` (the last cycle; weeks <= its last known week), are built with every change booked
    up to `cycle` and again with the same set minus one change; delta = with - without (units for
    qty, currency for price), one row per cell with delta != 0 exactly. `decoys` (E3a scratch
    store only) are diffed against the same with-all matrices: with = with-all + the decoy.
    Columns: ALTERS_COLUMNS + own_sku (the altered row is the change's own SKU)."""
    last = last_known_week(cycle)
    sales, prices = _restrict(sales, prices, skus)
    booked = _booked(changes, cycle) if not changes.empty else changes
    s_all, p_all = apply_changes(sales, prices, booked, cycle)
    m_all = input_matrices(s_all, p_all, skus=skus, last_week=last)
    rows: list[dict[str, Any]] = []
    for cid, sku in zip(booked["id"], booked["sku"], strict=True):
        rest = booked.loc[booked["id"] != cid]
        m = input_matrices(*apply_changes(sales, prices, rest, cycle), skus=skus, last_week=last)
        rows.extend(_diff(str(cid), str(sku), m_all, m))
    if decoys is not None:
        for d in decoys.to_dict("records"):
            spec = change_specs(pd.DataFrame([d]))
            m = input_matrices(*apply_specs(s_all, p_all, *spec), skus=skus, last_week=last)
            rows.extend(_diff(str(d["id"]), str(d["sku"]), m, m_all))
    return pd.DataFrame(rows, columns=pd.Index([*ALTERS_COLUMNS, "own_sku"]))


def _restrict(
    sales: pd.DataFrame, prices: pd.DataFrame, skus: list[str]
) -> tuple[pd.DataFrame, pd.DataFrame]:
    pool = sorted(set(skus))
    return (
        pd.DataFrame(sales.loc[sales["sku"].isin(pool)]),
        pd.DataFrame(prices.loc[prices["sku"].isin(pool)]),
    )


def known_matrices(
    sales: pd.DataFrame, prices: pd.DataFrame, changes: pd.DataFrame, cycle: str, skus: list[str]
) -> InputMatrices:
    """The input matrices as known at `cycle` (every change booked up to it applied): the
    with-all matrices of `change_alters`."""
    sales, prices = _restrict(sales, prices, skus)
    s_all, p_all = apply_changes(sales, prices, changes, cycle)
    return input_matrices(s_all, p_all, skus=skus, last_week=last_known_week(cycle))
