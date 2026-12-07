"""Rolling-origin backtest over the planning cycles (E1, E2; ADR-0018). Read-only, no writes.

Each cycle refits the configured LightGBM point model on data known at its as_of, exactly like the
cycles step (same features, same `theme_momentum` graph query) but on the *clean* history: no
SIMULATED change is applied and the model settings are the configured ones in every cycle (the
injected revisions and the model_bump are explanation ground truth, not part of the model's
accuracy). Conformal intervals and SHAP are skipped (only point forecasts are scored).

Baselines on the same origins and targets (lead = horizon + 1 from the last complete week):
seasonal naive (same week a season earlier), AutoETS and Croston (statsforecast).
Actuals: weekly units of the target week from the processed sales, missing = 0 units (the owner
rule used for FVA and the simulated personas).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, cast

import numpy as np
import pandas as pd
import relate

from forecasttrail.config import ProjectConfig
from forecasttrail.forecast.calendar import Cycle, planning_cycles
from forecasttrail.forecast.cycles import cycle_features, split_weekly
from forecasttrail.forecast.model import fit
from forecasttrail.ingest.pipeline import output_paths

COLUMNS = ["method", "sku", "cycle", "horizon", "target", "forecast"]


@dataclass(frozen=True)
class BacktestInputs:
    sales: pd.DataFrame  # sku, week_start, qty (original, unrevised)
    prices: pd.DataFrame
    skus: list[str]
    cycles: list[Cycle]


def load_inputs(cfg: ProjectConfig) -> BacktestInputs:
    paths = output_paths(cfg.paths.processed_dir)
    sales, prices = split_weekly(pd.read_parquet(paths["weekly_sales"]))
    skus = sorted(pd.read_parquet(paths["forecast_set"])["sku"].astype(str).tolist())
    sales = sales.loc[sales["sku"].isin(skus)].reset_index(drop=True)
    prices = prices.loc[prices["sku"].isin(skus)].reset_index(drop=True)
    return BacktestInputs(sales, prices, skus, planning_cycles(cfg.cycles, cfg.model))


def model_backtest(
    conn: relate.Connection,
    cfg: ProjectConfig,
    inp: BacktestInputs,
    drop: Sequence[str] = (),
    tm_cache: dict[date, pd.DataFrame] | None = None,
) -> pd.DataFrame:
    """LightGBM point forecasts of every cycle, without the features in `drop` (COLUMNS)."""
    parts = []
    for cycle in inp.cycles:
        feats = cycle_features(
            conn, cycle, inp.sales, inp.prices, skus=inp.skus, cfg=cfg, cache=tm_cache
        )
        features = [f for f in feats.features if f not in set(drop)]
        booster = fit(feats.train, features, cfg.model)
        p = feats.predict
        yhat = np.asarray(booster.predict(p[features].to_numpy(dtype=np.float64)), dtype=float)
        parts.append(
            pd.DataFrame(
                {
                    "sku": p["sku"].astype(str).to_numpy(),
                    "cycle": cycle.id,
                    "horizon": p["horizon"].astype(int).to_numpy(),
                    "target": pd.to_datetime(p["target"]).to_numpy(),
                    "forecast": yhat,
                }
            )
        )
    name = "lightgbm" if not drop else f"lightgbm-without-{'-'.join(drop)}"
    return pd.DataFrame(pd.concat(parts, ignore_index=True).assign(method=name)[COLUMNS])


def dense_history(sales: pd.DataFrame, skus: Sequence[str], last: pd.Timestamp) -> pd.DataFrame:
    """unique_id, ds, y: weekly units from each SKU's first sale to `last`, missing weeks = 0."""
    s = sales.loc[(sales["week_start"] <= last) & (sales["qty"] > 0)]
    first = s.groupby("sku")["week_start"].min()
    parts = []
    for sku in skus:
        if sku not in first.index:
            continue
        weeks = pd.date_range(first[sku], last, freq="W-MON")
        y = (
            s.loc[s["sku"] == sku]
            .groupby("week_start")["qty"]
            .sum()
            .reindex(weeks, fill_value=0)
            .to_numpy(dtype=float)
        )
        parts.append(pd.DataFrame({"unique_id": sku, "ds": weeks, "y": y}))
    return pd.concat(parts, ignore_index=True)


def baseline_backtest(cfg: ProjectConfig, inp: BacktestInputs) -> pd.DataFrame:
    """Seasonal naive, AutoETS and Croston forecasts on the cycles' origins and targets."""
    from statsforecast import StatsForecast  # noqa: PLC0415 - heavy import, E1 only
    from statsforecast.models import AutoETS, CrostonClassic  # noqa: PLC0415

    horizons = list(cfg.cycles.horizons)
    m = cfg.model.season_length
    weekly = inp.sales.groupby(["sku", "week_start"], as_index=False)["qty"].sum()
    lookup = weekly.set_index(["sku", "week_start"])["qty"]
    parts = []
    for cycle in inp.cycles:
        last = cast(pd.Timestamp, pd.Timestamp(cycle.last_week))
        targets = {h: last + pd.Timedelta(weeks=h + 1) for h in horizons}
        naive = [
            {
                "method": "seasonal_naive",
                "sku": sku,
                "cycle": cycle.id,
                "horizon": h,
                "target": t,
                "forecast": float(cast(Any, lookup.get((sku, t - pd.Timedelta(weeks=m)), 0.0))),
            }
            for sku in inp.skus
            for h, t in targets.items()
        ]
        parts.append(pd.DataFrame(naive))
        hist = dense_history(inp.sales, inp.skus, last)
        sf = StatsForecast(
            models=[AutoETS(season_length=cfg.eval.ets_season_length), CrostonClassic()],
            freq="W-MON",
            n_jobs=1,
        )
        fc = cast(pd.DataFrame, sf.forecast(df=hist, h=max(horizons) + 1))
        fc = fc.reset_index() if "unique_id" not in fc.columns else fc
        fc["ds"] = pd.to_datetime(fc["ds"])
        for col, method in (("AutoETS", "ets"), ("CrostonClassic", "croston")):
            for h, t in targets.items():
                sel = fc.loc[fc["ds"] == t]
                parts.append(
                    pd.DataFrame(
                        {
                            "method": method,
                            "sku": sel["unique_id"].astype(str).to_numpy(),
                            "cycle": cycle.id,
                            "horizon": h,
                            "target": sel["ds"].to_numpy(),
                            "forecast": np.clip(sel[col].to_numpy(dtype=float), 0.0, None),
                        }
                    )
                )
    return pd.DataFrame(pd.concat(parts, ignore_index=True)[COLUMNS])


def attach_actuals(fc: pd.DataFrame, sales: pd.DataFrame) -> pd.DataFrame:
    """Add `actual` (units sold in the target week; no row = 0 units)."""
    weekly = pd.DataFrame(sales.groupby(["sku", "week_start"], as_index=False)["qty"].sum())
    weekly = weekly.set_axis(["sku", "target", "actual"], axis=1)
    out = fc.merge(weekly, on=["sku", "target"], how="left")
    out["actual"] = out["actual"].fillna(0.0).astype(float)
    return out


def mase_scale(sales: pd.DataFrame, skus: Sequence[str], before: date, season: int) -> pd.Series:
    """Per SKU: in-sample mean |y_t - y_(t-season)| over the weeks up to `before` (from the first
    sale; missing weeks = 0). NaN when the scale is 0 or undefined."""
    hist = dense_history(sales, skus, cast(pd.Timestamp, pd.Timestamp(before)))
    out = {}
    for sku, g in hist.groupby("unique_id", sort=True):
        y = g["y"].to_numpy(dtype=float)
        d = np.abs(y[season:] - y[:-season]) if len(y) > season else np.array([])
        scale = float(d.mean()) if d.size else float("nan")
        out[str(sku)] = scale if scale > 0 else float("nan")
    return pd.Series(out, name="scale").reindex(list(skus))
