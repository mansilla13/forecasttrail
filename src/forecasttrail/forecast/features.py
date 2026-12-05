"""Feature panel for one planning cycle, built only from data known at `cycle.as_of` (pure).

Rows are (sku, origin, horizon): the origin is a complete week L (its Monday), the target is
week L + horizon + 1 (the week after L is the in-progress "cycle week", ADR-0007). Training rows
use every origin whose target is already known at as_of; prediction rows use the last complete
week, so their targets are cycle week + 1..4.

Features (names are the Driver names in the graph):
- lag_k: units sold in week L - (k - 1) (lag_1 = the last complete week); a lag equal to
  `season_length` is instead aligned to the target week (lag_52 = same week last year).
- rolling_w: mean weekly units over weeks L - w + 1 .. L.
- week_of_year, christmas_season: ISO week of the target week and its in-season flag.
- price: last known weekly price (forward-filled) at L.
- sku_age: weeks from the SKU's first selling week to the target week.
- theme_momentum: graph feature (queries/features/theme_momentum.cypher) at origin L.
- horizon: 1..4 (one model per cycle, horizon as a feature).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

import numpy as np
import pandas as pd

from forecasttrail.config import ModelCfg
from forecasttrail.forecast.calendar import Cycle

CALENDAR = ("week_of_year", "christmas_season")
OTHER = "OTHER"


def feature_names(model: ModelCfg) -> list[str]:
    return [
        *(f"lag_{k}" for k in model.lags),
        *(f"rolling_{w}" for w in model.rolling_windows),
        *CALENDAR,
        "price",
        "sku_age",
        "theme_momentum",
        "horizon",
    ]


def driver_sources(model: ModelCfg) -> dict[str, list[str]]:
    """Static lineage Driver -> Sources. OTHER has none (ADR-0007)."""
    out: dict[str, list[str]] = {}
    for name in feature_names(model):
        if name.startswith(("lag_", "rolling_")) or name == "sku_age":
            out[name] = ["sales_history"]
        elif name in CALENDAR:
            out[name] = ["calendar"]
        elif name == "price":
            out[name] = ["price_list"]
        elif name == "theme_momentum":
            out[name] = ["product_graph", "sales_history"]
        else:  # horizon: a property of the forecast set-up, i.e. of the model
            out[name] = ["model"]
    out[OTHER] = []
    return out


@dataclass(frozen=True)
class CycleFeatures:
    """Feature rows of one cycle. Columns: sku, origin, target, horizon (also a feature),
    every feature in feature_names, and y (units; NaN for prediction rows)."""

    train: pd.DataFrame
    predict: pd.DataFrame
    features: list[str]


def _matrix(df: pd.DataFrame, value: str, skus: list[str], weeks: pd.DatetimeIndex) -> np.ndarray:
    wide = df.pivot_table(index="sku", columns="week_start", values=value, aggfunc="mean")
    return wide.reindex(index=skus, columns=weeks).to_numpy(dtype=np.float64)


def _shift(m: np.ndarray, s: int) -> np.ndarray:
    """Column j of the result = column j - s of m (NaN where out of range); s may be negative."""
    out = np.full_like(m, np.nan)
    n = m.shape[1]
    if 0 <= s < n:
        out[:, s:] = m[:, : n - s]
    elif -n < s < 0:
        out[:, :s] = m[:, -s:]
    return out


def build_features(
    sales: pd.DataFrame,
    prices: pd.DataFrame,
    graph_features: pd.DataFrame,
    cycle: Cycle,
    *,
    skus: list[str],
    model: ModelCfg,
    horizons: list[int],
) -> CycleFeatures:
    """Feature rows for `skus` as known at `cycle.as_of`.

    sales: sku, week_start, qty. prices: sku, week_start, price. graph_features: sku, origin
    (Monday of the origin week), theme_momentum. Every input row after the last complete week
    is dropped first, so nothing after as_of can reach a feature or a target (leakage test).
    """
    last = pd.Timestamp(cycle.last_week)
    sales = sales.loc[sales["week_start"] <= last]
    prices = prices.loc[prices["week_start"] <= last]
    graph_features = graph_features.loc[graph_features["origin"] <= last]
    start = pd.Timestamp(cast(Any, sales["week_start"].min()))
    weeks = pd.date_range(start, last, freq="W-MON")
    n_sku, n_w = len(skus), len(weeks)

    q = _matrix(sales, "qty", skus, weeks)
    sold = np.nan_to_num(q) > 0
    first = np.where(sold.any(axis=1), sold.argmax(axis=1), n_w).astype(np.float64)
    col = np.arange(n_w)[None, :]
    q = np.where(col >= first[:, None], np.nan_to_num(q), np.nan)  # NaN before the first sale
    p = pd.DataFrame(_matrix(prices, "price", skus, weeks)).T.ffill().T.to_numpy()
    tm_wide = graph_features.pivot_table(
        index="sku", columns="origin", values="theme_momentum", aggfunc="mean"
    )
    tm = tm_wide.reindex(index=skus, columns=weeks).to_numpy(dtype=np.float64)

    qf = pd.DataFrame(q.T)
    rolling = {
        w: np.asarray(qf.rolling(w, min_periods=1).mean(), dtype=np.float64).T
        for w in model.rolling_windows
    }

    parts = []
    for h in horizons:
        lead = h + 1  # target index = origin index + lead
        cols: dict[str, np.ndarray] = {}
        for k in model.lags:
            cols[f"lag_{k}"] = _shift(q, k - lead) if k == model.season_length else _shift(q, k - 1)
        for w in model.rolling_windows:
            cols[f"rolling_{w}"] = rolling[w]
        targets = weeks + np.timedelta64(7 * lead, "D")
        woy = targets.isocalendar().week.to_numpy(dtype=np.float64)
        lo, hi = model.christmas_weeks
        cols["week_of_year"] = np.broadcast_to(woy, (n_sku, n_w))
        cols["christmas_season"] = np.broadcast_to(
            ((woy >= lo) & (woy <= hi)).astype(np.float64), (n_sku, n_w)
        )
        cols["price"] = p
        cols["sku_age"] = (col + lead) - first[:, None]
        cols["theme_momentum"] = tm
        cols["horizon"] = np.full((n_sku, n_w), float(h))
        cols["y"] = _shift(q, -lead)
        frame = pd.DataFrame({k: np.asarray(v).ravel() for k, v in cols.items()})
        frame.insert(0, "sku", np.repeat(np.array(skus, dtype=object), n_w))
        frame.insert(1, "origin", np.tile(weeks.to_numpy(), n_sku))
        frame.insert(2, "target", np.tile(targets.to_numpy(), n_sku))
        frame["_origin_ix"] = np.tile(np.arange(n_w), n_sku)
        frame["_known"] = np.ravel(col >= first[:, None])
        parts.append(frame)
    panel = pd.concat(parts, ignore_index=True)
    known = panel["_known"].to_numpy(dtype=bool)
    is_last = panel["_origin_ix"].to_numpy() == n_w - 1
    train = panel.loc[known & ~is_last & panel["y"].notna().to_numpy()]
    predict = panel.loc[known & is_last]
    drop = ["_origin_ix", "_known"]
    train = train.drop(columns=drop).sort_values(["horizon", "sku", "origin"], kind="stable")
    predict = predict.drop(columns=drop).sort_values(["sku", "horizon"], kind="stable")
    return CycleFeatures(
        train.reset_index(drop=True), predict.reset_index(drop=True), feature_names(model)
    )


def elevated_season(
    sales: pd.DataFrame, skus: list[str], year: int, window: int, baseline_weeks: int
) -> tuple[int, int]:
    """ISO weeks (first, last) of the longest run of elevated volume in calendar `year`.

    Total units of `skus` per ISO week of `year`, smoothed by a centred `window`-week rolling
    mean, divided by the year's median weekly total; a week is elevated when its ratio exceeds
    every ratio of ISO weeks 1..baseline_weeks (the first half of the year); the season is the
    longest run of consecutive elevated weeks (ties: the later run). Used to derive
    settings.model.christmas_weeks from data before the first cycle only (ADR-0008).
    """
    s = sales.loc[sales["sku"].isin(skus)]
    s = s.loc[s["week_start"].dt.isocalendar().year == year]
    total = s.groupby("week_start")["qty"].sum().sort_index()
    weeks = pd.DatetimeIndex(total.index).isocalendar().week.to_numpy()
    ratio = total.rolling(window, center=True, min_periods=1).mean() / total.median()
    threshold = float(ratio.to_numpy()[weeks <= baseline_weeks].max())
    best: tuple[int, int] = (0, -1)
    start = None
    flags = [*(ratio > threshold).to_numpy().tolist(), False]
    for i, on in enumerate(flags):
        if on and start is None:
            start = i
        elif not on and start is not None:
            if i - 1 - start >= best[1] - best[0]:
                best = (start, i - 1)
            start = None
    if best[1] < 0:
        raise ValueError(f"no week of {year} exceeds the first-half level {threshold:.3f}")
    return int(weeks[best[0]]), int(weeks[best[1]])
