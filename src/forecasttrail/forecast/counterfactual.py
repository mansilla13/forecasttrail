"""Counterfactual effect of each injected change on the forecasts of its cycle (E3a, ADR-0020).

Models are not persisted, so the cycle-c model is refit exactly as the cycles step fits it
(changes booked up to c applied, `sim.model_for_cycle`, seeded deterministic LightGBM) and must
reproduce the stored forecasts of cycle c before any counterfactual is computed (`RefitError`
otherwise). Then, without retraining:
- data_revision / price_change: the same booster predicts the rows rebuilt from the history
  with the changes booked *at c* removed (earlier changes kept). A SKU has at most one change
  per cycle, so this resets exactly that change's features;
- model_bump: a model with the pre-bump settings, fitted on the same training rows, predicts the
  same rows (the model itself is the changed "feature").
Effect = (value - value_cf) / value per (sku, target week). Read-only (graph reads go through the
theme_momentum query only).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, cast

import numpy as np
import pandas as pd
import relate

from forecasttrail.config import ModelCfg, ProjectConfig
from forecasttrail.forecast.calendar import Cycle, iso_week, model_version
from forecasttrail.forecast.cycles import cycle_features
from forecasttrail.forecast.features import CycleFeatures
from forecasttrail.forecast.model import fit
from forecasttrail.sim import model_for_cycle

MODEL_KIND = "model_bump"


class RefitError(RuntimeError):
    """The refit model does not reproduce the stored forecasts of a cycle."""


@dataclass(frozen=True)
class CycleEffects:
    effects: pd.DataFrame  # change_id, kind, sku, target_week, value, value_cf, effect
    refit: dict[str, Any]  # cycle, n, max_rel_diff, ok


def _predict(booster: Any, feats: CycleFeatures) -> pd.DataFrame:
    p = feats.predict
    raw = np.asarray(
        booster.predict(p[feats.features].to_numpy(dtype=np.float64), raw_score=True), dtype=float
    )
    return pd.DataFrame(
        {
            "sku": p["sku"].astype(str).to_numpy(),
            "target_week": [iso_week(cast(date, pd.Timestamp(t).date())) for t in p["target"]],
            "value": np.exp(raw),
        }
    )


def cycle_effects(  # noqa: PLR0917
    conn: relate.Connection,
    cfg: ProjectConfig,
    cycle: Cycle,
    sales: pd.DataFrame,
    prices: pd.DataFrame,
    skus: list[str],
    changes: pd.DataFrame,
    stored: pd.DataFrame,
    tm_cache: dict[date, pd.DataFrame] | None = None,
) -> CycleEffects:
    """Refit cycle `cycle`, check it against `stored` (sku, target_week, value of that cycle),
    then return the counterfactual effect of every change booked at the cycle."""
    model: ModelCfg = model_for_cycle(cfg.model, changes, cycle.id, cfg.simulation)
    c = replace(cycle, model_version=model_version(model))
    ccfg = cfg.model_copy(update={"model": model})
    feats = cycle_features(
        conn, c, sales, prices, skus=skus, cfg=ccfg, changes=changes, cache=tm_cache
    )
    booster = fit(feats.train, feats.features, model)
    refit = _predict(booster, feats)
    check = refit.merge(stored, on=["sku", "target_week"], suffixes=("", "_stored"))
    rel = np.abs(check["value"].to_numpy() / check["value_stored"].to_numpy() - 1.0)
    max_rel = float(rel.max()) if len(rel) else float("nan")
    tol = cfg.eval.e3a_refit_tolerance
    info = {"cycle": cycle.id, "n": len(check), "n_stored": len(stored),
            "max_rel_diff": max_rel, "tolerance": tol,
            "ok": len(check) == len(stored) == len(refit) and max_rel <= tol}  # fmt: skip
    if not info["ok"]:
        raise RefitError(f"refit of {cycle.id} does not reproduce the stored forecasts: {info}")

    at_c = changes.loc[changes["cycle"].astype(str) == cycle.id]
    parts = []
    sku_changes = at_c.loc[at_c["kind"] != MODEL_KIND]
    if not sku_changes.empty:
        rest = changes.loc[~changes["id"].isin(sku_changes["id"])]
        feats_cf = cycle_features(
            conn, c, sales, prices, skus=skus, cfg=ccfg, changes=rest, cache=tm_cache
        )
        cf = _predict(booster, feats_cf).rename(columns={"value": "value_cf"})
        sub = refit.merge(cf, on=["sku", "target_week"])
        for ch in sku_changes.to_dict("records"):
            rows = sub.loc[sub["sku"] == str(ch["sku"])]
            parts.append(rows.assign(change_id=ch["id"], kind=ch["kind"]))
    bump = at_c.loc[at_c["kind"] == MODEL_KIND]
    if not bump.empty:
        before = changes.loc[changes["kind"] != MODEL_KIND]
        pre = model_for_cycle(cfg.model, before, cycle.id, cfg.simulation)
        cf = _predict(fit(feats.train, feats.features, pre), feats)
        sub = refit.merge(cf.rename(columns={"value": "value_cf"}), on=["sku", "target_week"])
        parts.append(sub.assign(change_id=str(bump["id"].iloc[0]), kind=MODEL_KIND))
    cols = ["change_id", "kind", "sku", "target_week", "value", "value_cf"]
    if parts:
        effects = pd.DataFrame(pd.concat(parts, ignore_index=True)[cols])
    else:
        effects = pd.DataFrame(columns=pd.Index(cols))
    effects["effect"] = (effects["value"] - effects["value_cf"]) / effects["value"]
    return CycleEffects(effects, info)


def change_effects(  # noqa: PLR0917
    conn: relate.Connection,
    cfg: ProjectConfig,
    cycles: Sequence[Cycle],
    sales: pd.DataFrame,
    prices: pd.DataFrame,
    skus: list[str],
    changes: pd.DataFrame,
    stored: pd.DataFrame,
    tm_cache: dict[date, pd.DataFrame] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(effects, refit checks) over every cycle in `cycles` that has a change booked.
    stored: sim/statistical_forecasts rows (sku, cycle, target_week, value)."""
    booked = set(changes["cycle"].astype(str))
    effects, checks = [], []
    for cycle in cycles:
        if cycle.id not in booked:
            continue
        st = pd.DataFrame(stored.loc[stored["cycle"] == cycle.id, ["sku", "target_week", "value"]])
        res = cycle_effects(conn, cfg, cycle, sales, prices, skus, changes, st, tm_cache)
        effects.append(res.effects)
        checks.append(res.refit)
    return pd.concat(effects, ignore_index=True), pd.DataFrame(checks)
