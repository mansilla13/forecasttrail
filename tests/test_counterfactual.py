"""forecast/counterfactual.py on the built track-A store (ADR-0020), one cycle: the model_bump
cycle, which also has data revisions and price changes booked, so one refit covers every path.
Skipped when the store has no simulation or the processed data is missing."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np
import pandas as pd
import pytest
import relate

from forecasttrail.config import get_config
from forecasttrail.forecast.backtest import BacktestInputs, load_inputs
from forecasttrail.forecast.calendar import planning_cycles
from forecasttrail.forecast.counterfactual import (
    MODEL_KIND,
    CycleEffects,
    Refit,
    RefitError,
    cycle_effects,
    refit_cycle,
)
from forecasttrail.graph import run_query
from forecasttrail.sim import model_for_cycle
from forecasttrail.sim.step import CHANGES_CSV, read_changes_csv

CFG = get_config()
NOT_FEATURES = {"sku", "origin", "target", "y"}


@dataclass
class Case:
    refit: Refit
    res: CycleEffects
    stored: pd.DataFrame
    changes: pd.DataFrame
    at_c: pd.DataFrame
    inputs: BacktestInputs


@pytest.fixture(scope="module")
def case(built_store: relate.Connection) -> Iterator[Case]:
    if not run_query(built_store, "sim/planners"):
        pytest.skip("no simulation in the built store (run `ft build --step simulation`)")
    gt = CFG.paths.ground_truth_dir / CHANGES_CSV
    if not gt.is_file():
        pytest.skip("no data/ground_truth/changes.csv")
    try:
        inp = load_inputs(CFG)
    except FileNotFoundError:
        pytest.skip("no processed data (run `ft data`)")
    changes = read_changes_csv(gt)
    bump = changes.loc[changes["kind"] == MODEL_KIND, "cycle"].astype(str)
    if bump.empty:
        pytest.skip("no model_bump in the ground truth")
    cycle = next(c for c in planning_cycles(CFG.cycles, CFG.model) if c.id == bump.iloc[0])
    fc = pd.DataFrame(run_query(built_store, "sim/statistical_forecasts"))
    fc["sku"] = fc["sku"].astype(str)
    stored = pd.DataFrame(fc.loc[fc["cycle"] == cycle.id, ["sku", "target_week", "value"]])
    tm: dict = {}
    refit = refit_cycle(built_store, CFG, cycle, inp.sales, inp.prices, inp.skus, changes, tm)
    res = cycle_effects(built_store, CFG, cycle, inp.sales, inp.prices, inp.skus, changes,
                        stored, tm, refit=refit)  # fmt: skip
    at_c = changes.loc[changes["cycle"].astype(str) == cycle.id]
    yield Case(refit, res, stored, changes, at_c, inp)


def test_refit_reproduces_stored_forecasts(case: Case) -> None:
    """(a) the cycles-step recipe refit matches every stored forecast of the cycle."""
    info = case.res.refit
    assert info["ok"] and info["n"] == info["n_stored"] == len(case.stored) > 0
    assert info["max_rel_diff"] <= CFG.eval.e3a_refit_tolerance
    m = case.refit.predicted.merge(case.stored, on=["sku", "target_week"], suffixes=("", "_s"))
    assert np.allclose(m["value"], m["value_s"], rtol=CFG.eval.e3a_refit_tolerance, atol=0)


def test_perturbed_stored_values_raise_refit_error(case: Case, built_store) -> None:
    """(b) stored values x (1 + 1000 x eval.e3a_refit_tolerance), far above the tolerance, make
    cycle_effects raise before any counterfactual is computed (the refit is reused, so no extra
    fit)."""
    factor = 1.0 + 1000.0 * CFG.eval.e3a_refit_tolerance
    bad = case.stored.assign(value=case.stored["value"] * factor)
    inp = case.inputs
    cycle = case.refit.cycle
    with pytest.raises(RefitError, match="does not reproduce"):
        cycle_effects(built_store, CFG, cycle, inp.sales, inp.prices, inp.skus,
                      case.changes, bad, refit=case.refit)  # fmt: skip


def test_feature_diff_is_limited_to_changed_skus_and_columns(case: Case) -> None:
    """(c) rows with vs without the changes booked at the cycle differ only for the changed SKUs,
    and only in lags / rolling means for a data revision and only in price for a price change."""
    a, b = case.res.rows.reset_index(drop=True), case.res.rows_cf
    assert b is not None
    b = b.reset_index(drop=True)
    assert a["sku"].tolist() == b["sku"].tolist() and a["horizon"].tolist() == b["horizon"].tolist()
    kinds = {str(r["sku"]): str(r["kind"]) for r in case.at_c.to_dict("records")
             if r["kind"] != MODEL_KIND}  # fmt: skip
    assert set(kinds.values()) == {"data_revision", "price_change"}
    changed: dict[str, set[str]] = {}
    for col in [c for c in a.columns if c not in NOT_FEATURES]:
        x, y = a[col].to_numpy(dtype=float), b[col].to_numpy(dtype=float)
        diff = ~((x == y) | (np.isnan(x) & np.isnan(y)))
        for sku in set(a.loc[diff, "sku"].astype(str)):
            changed.setdefault(sku, set()).add(col)
    assert set(changed) == set(kinds)  # every changed SKU moves, no other SKU does
    for sku, cols in changed.items():
        if kinds[sku] == "price_change":
            assert cols == {"price"}, (sku, cols)
        else:
            assert cols and all(c.startswith(("lag_", "rolling_")) for c in cols), (sku, cols)
            assert f"lag_{CFG.model.season_length}" not in cols  # target-aligned, a year back


def test_effects_are_zero_for_skus_without_a_change(case: Case) -> None:
    """(d) the same booster on the rows without the cycle's changes gives the stored forecast
    (within eval.e3a_refit_tolerance) for every SKU that has no change booked at the cycle."""
    sku_cf = case.res.sku_cf
    assert sku_cf is not None
    changed = set(case.at_c["sku"].astype(str)) - {""}
    other = sku_cf.loc[~sku_cf["sku"].isin(sorted(changed))]
    assert len(other) == len(sku_cf) - len(CFG.cycles.horizons) * len(changed) > 0
    m = other.merge(case.stored, on=["sku", "target_week"], suffixes=("", "_stored"))
    assert len(m) == len(other)
    tol = CFG.eval.e3a_refit_tolerance
    assert np.allclose(m["value_cf"], m["value_stored"], rtol=tol, atol=0)
    eff = case.res.effects
    assert set(eff.loc[eff["kind"] != MODEL_KIND, "sku"]) == changed


def test_bump_counterfactual_uses_pre_bump_settings_on_the_same_rows(case: Case) -> None:
    """(e) the bump counterfactual is a model with the configured (pre-bump) settings, fitted on
    the cycle's own training rows and predicting the cycle's own prediction rows; its effect rows
    cover every forecast of the cycle, with value = the refit (bumped) forecast."""
    res = case.res
    assert res.bump_model is not None and res.bump_rows is not None
    bumped = model_for_cycle(CFG.model, case.changes, case.refit.cycle.id, CFG.simulation)
    assert case.refit.model == bumped and bumped != CFG.model
    assert res.bump_model == CFG.model  # pre-bump = configured settings
    assert res.bump_rows is case.refit.feats.predict is res.rows  # same rows, same object
    bump = res.effects.loc[res.effects["kind"] == MODEL_KIND]
    assert len(bump) == len(case.stored)
    m = bump.merge(case.refit.predicted, on=["sku", "target_week"], suffixes=("", "_refit"))
    assert (m["value"] == m["value_refit"]).all()
    assert (bump["value_cf"] > 0).all() and (bump["effect"] != 0).any()
