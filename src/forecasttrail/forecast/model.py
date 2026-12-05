"""LightGBM tweedie model, split-conformal p10/p90 and exact TreeSHAP drivers (pure).

One global model per cycle with horizon as a feature (ADR-0007), so a cycle has one SHAP base
value (stored on Cycle.base_value). SHAP comes from LightGBM's own TreeSHAP
(`pred_contrib=True`) on the raw score, which for tweedie is log(mean): base + sum of the
contributions = log(prediction) up to float rounding.

Quantiles (ADR-0007): split conformal. A calibration model is fitted on targets up to
as_of - conformal_weeks; its log1p residuals on the later, already known targets give per-horizon
quantiles that widen the final model's forecast multiplicatively in log1p space.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd

from forecasttrail.config import ModelCfg
from forecasttrail.forecast.features import OTHER, CycleFeatures

ADDITIVITY_TOL = 1e-6


def lgb_params(model: ModelCfg) -> dict[str, Any]:
    return {
        "objective": model.objective,
        "tweedie_variance_power": model.tweedie_variance_power,
        "learning_rate": model.learning_rate,
        "num_leaves": model.num_leaves,
        "min_child_samples": model.min_child_samples,
        "seed": model.seed,
        "deterministic": True,
        "force_row_wise": True,
        "num_threads": model.num_threads,
        "verbosity": -1,
    }


def fit(train: pd.DataFrame, features: list[str], model: ModelCfg) -> lgb.Booster:
    data = lgb.Dataset(
        train[features].to_numpy(dtype=np.float64),
        label=train["y"].to_numpy(dtype=np.float64),
        feature_name=features,
        free_raw_data=True,
    )
    return lgb.train(lgb_params(model), data, num_boost_round=model.n_estimators)


def conformal_offsets(
    train: pd.DataFrame, features: list[str], model: ModelCfg
) -> dict[int, tuple[float, float]]:
    """Per horizon: (low, high) quantiles of log1p(y) - log1p(yhat) on a temporal hold-out.

    The calibration model sees only targets up to `cut` = last known target - conformal_weeks;
    residuals come from rows whose origin is >= cut (features known after the fit, targets known
    at as_of), so the hold-out is out of sample and inside the cycle's own data.
    """
    cut = train["target"].max() - np.timedelta64(7 * model.conformal_weeks, "D")
    booster = fit(train.loc[train["target"] <= cut], features, model)
    cal = train.loc[train["origin"] >= cut]
    yhat = booster.predict(cal[features].to_numpy(dtype=np.float64))
    resid = np.log1p(cal["y"].to_numpy()) - np.log1p(np.asarray(yhat, dtype=np.float64))
    lo, hi = model.quantiles
    horizon = cal["horizon"].to_numpy(dtype=np.float64)
    out: dict[int, tuple[float, float]] = {}
    for h in np.unique(horizon):
        r = resid[horizon == h]
        out[int(h)] = (float(np.quantile(r, lo)), float(np.quantile(r, hi)))
    return out


@dataclass(frozen=True)
class CycleForecast:
    """Predictions of one cycle. `contrib` columns = features (log scale), rows = predict."""

    predict: pd.DataFrame  # predict rows + log_value, value, p10, p90
    contrib: np.ndarray  # (n, n_features) SHAP on the log scale
    base_value: float
    features: list[str]


def forecast(feats: CycleFeatures, model: ModelCfg) -> CycleForecast:
    """Train on the cycle's data, predict every horizon, attach p10/p90 and SHAP."""
    features = feats.features
    booster = fit(feats.train, features, model)
    x = feats.predict[features].to_numpy(dtype=np.float64)
    raw = np.asarray(booster.predict(x, raw_score=True), dtype=np.float64)
    contrib_all = np.asarray(booster.predict(x, pred_contrib=True), dtype=np.float64)
    contrib, bases = contrib_all[:, :-1], contrib_all[:, -1]
    if len(bases) and np.ptp(bases) > 1e-12:
        raise ValueError(f"SHAP base value differs across rows (spread {np.ptp(bases):g})")
    base = float(bases[0]) if len(bases) else 0.0
    err = np.abs(base + contrib.sum(axis=1) - raw)
    if len(err) and err.max() > ADDITIVITY_TOL:
        raise ValueError(f"SHAP not additive: max error {err.max():g}")
    value = np.exp(raw)
    offsets = conformal_offsets(feats.train, features, model)
    h = feats.predict["horizon"].astype(int).to_numpy()
    lo = np.array([offsets.get(int(k), (0.0, 0.0))[0] for k in h])
    hi = np.array([offsets.get(int(k), (0.0, 0.0))[1] for k in h])
    p10 = np.clip(np.expm1(np.log1p(value) + lo), 0.0, None)
    p90 = np.expm1(np.log1p(value) + hi)
    out = feats.predict.assign(
        log_value=raw, value=value, p10=np.minimum(p10, value), p90=np.maximum(p90, value)
    )
    return CycleForecast(out.reset_index(drop=True), contrib, base, features)


def top_drivers(
    contrib: np.ndarray, values: np.ndarray, features: list[str], k: int
) -> list[list[dict[str, Any]]]:
    """Per row: top-k features by |shap| (ties: feature order) as rank 1..k, then OTHER
    (rank k+1, feature_value None) = sum of the remaining contributions."""
    order = np.argsort(-np.abs(contrib), axis=1, kind="stable")
    out = []
    for i in range(contrib.shape[0]):
        top = order[i, :k]
        rest = order[i, k:]
        rows = [
            {
                "driver": features[j],
                "shap": float(contrib[i, j]),
                "rank": r,
                "feature_value": None if np.isnan(values[i, j]) else float(values[i, j]),
            }
            for r, j in enumerate(top, start=1)
        ]
        rows.append(
            {
                "driver": OTHER,
                "shap": float(contrib[i, rest].sum()),
                "rank": len(top) + 1,
                "feature_value": None,
            }
        )
        out.append(rows)
    return out
