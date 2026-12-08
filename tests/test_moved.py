"""Explanation evidence (ADR-0023): (Change)-[:MOVED {effect}]->(Forecast).

Pure: moved_rows keeps only nonzero effects and points at the change cycle's forecast; the demo /
`ft explain` sentence prints the effect as value / value_cf, a missing edge as no measurable
effect. Built store: the stored effects equal a fresh `cycle_effects` recompute of the model_bump
cycle (every change kind) within eval.e3a_refit_tolerance; every real change with a nonzero effect
has its edges and only those; no decoy has MOVED; both explainers return the stored effect.
"""

from __future__ import annotations

import math

import pandas as pd
import pytest
import relate

from forecasttrail.agent.demo import (
    TIMES,
    change_sentence,
    driver_sentence,
    effect_text,
    reach_text,
)
from forecasttrail.agent.tools import ChangeReach, DriverChange, NamedChange
from forecasttrail.config import get_config
from forecasttrail.explain import ChangeItem, change_items, effect_ratio
from forecasttrail.forecast.backtest import load_inputs
from forecasttrail.forecast.calendar import planning_cycles
from forecasttrail.forecast.counterfactual import MODEL_KIND, cycle_effects
from forecasttrail.graph import run_query
from forecasttrail.sim.moved import forecast_id, moved_rows
from forecasttrail.sim.step import CHANGES_CSV, read_changes_csv

CFG = get_config()


# ---------------------------------------------------------------- pure


def test_moved_rows_keep_nonzero_effects_on_the_change_cycle() -> None:
    changes = pd.DataFrame({"id": ["a", "b"], "cycle": ["2011-W31", "2011-W35"]})
    effects = pd.DataFrame(
        {
            "change_id": ["a", "a", "b"],
            "sku": ["85123A", "85123A", "22079"],
            "target_week": ["2011-W32", "2011-W33", "2011-W36"],
            "effect": [0.0, -0.2, 0.1],
        }
    )
    assert moved_rows(effects, changes) == [
        {"id": "a", "forecast": "85123A:2011-W31:2011-W33", "effect": -0.2},
        {"id": "b", "forecast": "22079:2011-W35:2011-W36", "effect": 0.1},
    ]


def test_effect_ratio_and_text() -> None:
    assert effect_ratio(None) is None
    assert effect_ratio(0.2) == pytest.approx(1.25)  # value = 1.25 * value_cf
    assert f"moved this forecast {TIMES}1.25 (+25.0%)" in effect_text(1.25, "2011-W31", "2011-W31")
    assert f"{TIMES}0.80 (-20.0%)" in effect_text(0.8)
    assert effect_text(None) == "counterfactual effect on this forecast: none measurable"
    # an effect measured on an earlier cycle's forecast is never "this forecast"
    wider = effect_text(1.25, "2011-W31", "2011-W32")
    assert "this forecast" not in wider
    assert f"moved the 2011-W31 forecast (where the change entered) {TIMES}1.25" in wider
    assert effect_text(None, "2011-W31", "2011-W32") == (
        "counterfactual effect on the 2011-W31 forecast (where the change entered): none measurable"
    )
    assert effect_text(1.25, "2011-W31", "2011-W31", joint_with=1).endswith(
        ", together with 1 other change(s) booked in that cycle"
    )
    reach = [ChangeReach(driver="rolling_12", factor=1.18, reads_changed_weeks=True),
             ChangeReach(driver="sku_age", factor=1.3, reads_changed_weeks=False)]  # fmt: skip
    c = NamedChange(effect_ratio=1 / 0.85, vs_without_change="+17.6% vs. without the change",
                    description="Simulated: revision", effect_cycle="2011-W32",
                    joint_with=0, reached_via=reach)  # fmt: skip
    text = change_sentence(c, "2011-W32")
    assert text.startswith("Simulated: revision")
    assert f"this change moved this forecast {TIMES}1.18" in text
    assert text.endswith(
        "reached via: rolling_12 (reads the changed weeks), sku_age (does not read the changed weeks)"
    )
    other = c.model_copy(update={"effect_ratio": None, "effect_cycle": "2011-W31"})
    assert "on the 2011-W31 forecast (where the change entered): none measurable" in (
        change_sentence(other, "2011-W32")
    )
    bump = ChangeReach(driver="base_value", factor=1.01, reads_changed_weeks=None)
    assert reach_text(bump) == "base_value (n/a: model change)"
    d = DriverChange(driver="price", factor=0.9, source="price_list", overrides=[])
    assert driver_sentence(d) == "price -10.0% (data source: price_list)"


def test_change_items_read_description_effect_and_cycle() -> None:
    row = {
        "changes": [
            {"description": "a", "effect": 0.1, "effect_cycle": "2011-W31", "joint_with": 0},
            {"description": "b", "effect": None, "effect_cycle": "2011-W32", "joint_with": 2},
            None,
        ]
    }
    assert change_items(row) == [
        ChangeItem("a", 0.1, "2011-W31", 0), ChangeItem("b", None, "2011-W32", 2)
    ]  # fmt: skip
    assert change_items({"changes": None}) == []


def test_fixture_wider_window_labels_the_entry_cycle(fixture_graph: relate.Connection) -> None:
    """explain/change over a window ending after the change's cycle: the fixture's 2011-W31
    price change, explained on the W31 forecast, carries effect_cycle W31 and the tool sentence
    says "this forecast"; any other c2 would label it with W31."""
    from forecasttrail.agent.demo import explain_text  # noqa: PLC0415
    from forecasttrail.agent.tools import explain_change, forecast_history  # noqa: PLC0415

    e = explain_change(fixture_graph, "85123A", "2011-W32", "2011-W30", "2011-W31", "v1")
    (price,) = e.changes
    assert price.effect_cycle == "2011-W31" and price.joint_with == 0
    text = explain_text(forecast_history(fixture_graph, "85123A", "2011-W32"), e)
    assert "moved this forecast" in text
    relabeled = e.model_copy(update={"to_cycle": "2011-W32"})
    assert "moved the 2011-W31 forecast (where the change entered)" in explain_text(
        forecast_history(fixture_graph, "85123A", "2011-W32"), relabeled
    )


# ---------------------------------------------------------------- built store


def _moved(built_store: relate.Connection) -> pd.DataFrame:
    if not run_query(built_store, "sim/planners"):
        pytest.skip("no simulation in the built store (run `ft build --step simulation`)")
    rows = run_query(built_store, "sim/moved")
    if not rows:
        pytest.skip("the built store predates ADR-0023 (no MOVED edges): rebuild it")
    return pd.DataFrame(rows)


def test_built_store_moved_matches_a_fresh_recompute(built_store: relate.Connection) -> None:
    """The model_bump cycle (it also has data revisions and price changes booked): the MOVED
    edges of its changes are exactly the nonzero effects of a fresh cycle_effects, each equal
    within eval.e3a_refit_tolerance."""
    stored_moved = _moved(built_store)
    gt = CFG.paths.ground_truth_dir / CHANGES_CSV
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
    res = cycle_effects(built_store, CFG, cycle, inp.sales, inp.prices, inp.skus, changes,
                        stored, {})  # fmt: skip
    assert set(res.effects["kind"]) == {"data_revision", "price_change", MODEL_KIND}
    fresh = {
        (str(r["change_id"]), forecast_id(str(r["sku"]), cycle.id, str(r["target_week"]))): float(
            r["effect"]
        )
        for r in res.effects.to_dict("records")
        if float(r["effect"]) != 0.0
    }
    mine = stored_moved.loc[stored_moved["cycle"] == cycle.id]
    got = {(str(r["id"]), str(r["forecast"])): float(r["effect"]) for r in mine.to_dict("records")}
    assert set(got) == set(fresh)
    tol = CFG.eval.e3a_refit_tolerance
    assert all(math.isclose(got[k], fresh[k], rel_tol=tol, abs_tol=tol) for k in fresh)


def test_built_store_moved_edges_cover_real_changes_only(built_store: relate.Connection) -> None:
    """Every MOVED edge starts at a real injected change (no decoy) and ends at a forecast of
    that change's cycle on its SKU (all SKUs for the model_bump), with a nonzero effect; every
    change kind has edges."""
    moved = _moved(built_store)
    changes = read_changes_csv(CFG.paths.ground_truth_dir / CHANGES_CSV)
    assert not run_query(built_store, "eval/decoy_count")[0]["n"]
    by_id = {str(r["id"]): r for r in changes.to_dict("records")}
    assert set(moved["id"]) <= set(by_id)  # no decoy or unknown change
    for r in moved.to_dict("records"):
        ch = by_id[str(r["id"])]
        assert r["cycle"] == str(ch["cycle"]) and r["effect"] != 0.0
        assert r["kind"] == ch["kind"]
        if ch["kind"] != MODEL_KIND:
            assert r["sku"] == str(ch["sku"])
    # A change without any edge moved none of its cycle's forecasts (e.g. a price change whose
    # price feature the trees never split on near its value): test_built_store_moved_matches_a_
    # fresh_recompute and ..._equals_e3a_effects check that such effects are exactly zero.
    assert {by_id[i]["kind"] for i in set(moved["id"])} == {
        "data_revision",
        "price_change",
        MODEL_KIND,
    }


def test_built_store_explainers_return_the_stored_effect(built_store: relate.Connection) -> None:
    """For a MOVED edge of each kind on a scoreable transition (c1 = previous cycle), both
    explainers list the change with exactly the edge's effect when they name it."""
    moved = _moved(built_store)
    cycles = [c.id for c in planning_cycles(CFG.cycles, CFG.model)]
    eps = CFG.explain.lineage_epsilon
    checked = 0
    desc = {str(r["id"]): str(r["description"]) for r in run_query(built_store, "sim/changes")}
    for kind, grp in moved.groupby("kind"):
        g = grp.loc[grp["cycle"] != cycles[0]].sort_values(by=["id", "forecast"])
        named = False
        for r in g.head(20).to_dict("records"):
            c2 = str(r["cycle"])
            c1 = cycles[cycles.index(c2) - 1]
            params = {"sku": r["sku"], "week": r["target_week"], "c1": c1, "c2": c2}
            for query, extra in (("explain/change", {}), ("explain/change_lineage", {"eps": eps})):
                items = [i for row in run_query(built_store, query, {**params, **extra})
                         for i in change_items(row)]  # fmt: skip
                for i in items:
                    if i.description == desc[str(r["id"])]:
                        assert i.effect == pytest.approx(r["effect"], abs=1e-12), (kind, query)
                        assert i.effect_cycle == c2 and i.joint_with == 0
                        named = True
                        checked += 1
            if named:
                break
        assert named, f"no {kind} MOVED edge is named by the explainers"
    assert checked


def test_built_store_moved_equals_e3a_effects(built_store: relate.Connection) -> None:
    """Same scale and values as E3a's effect column (ADR-0020): every scored injected pair in
    eval/results/e3a_cases.csv with a nonzero effect has its MOVED edge with that effect (within
    eval.e3a_refit_tolerance), and a pair with a zero effect has none."""
    moved = _moved(built_store)
    path = CFG.paths.eval_dir / "e3a_cases.csv"
    if not path.is_file():
        pytest.skip("no E3a cases (run `ft eval e3a`)")
    cases = pd.read_csv(path, keep_default_na=False)
    cases = cases.loc[cases["group"].isin(["data_revision", "price_change", MODEL_KIND])]
    got = {(str(r["id"]), str(r["forecast"])): float(r["effect"]) for r in moved.to_dict("records")}
    tol = CFG.eval.e3a_refit_tolerance
    assert len(cases)
    for r in cases.to_dict("records"):
        key = (str(r["change_id"]), forecast_id(str(r["sku"]), str(r["c2"]), str(r["week"])))
        effect = float(r["effect"])
        if effect == 0.0:
            assert key not in got
        else:
            assert math.isclose(got[key], effect, rel_tol=tol, abs_tol=tol), key


def test_built_store_wider_window_effect_is_the_entry_cycles(
    built_store: relate.Connection,
) -> None:
    """Review case: 15056BL, week 2011-W33, c1 2011-W30, c2 2011-W32. The revision booked at W31
    is named with its effect on the W31 forecast (effect_cycle W31, value of that MOVED edge), and
    the sentence never calls it "this forecast"; on the W30 -> W31 transition it is "this
    forecast"."""
    moved = _moved(built_store)
    from forecasttrail.agent.demo import explain_text  # noqa: PLC0415
    from forecasttrail.agent.tools import explain_change, forecast_history  # noqa: PLC0415

    sku, week = "15056BL", "2011-W33"
    row = moved.loc[(moved["sku"] == sku) & (moved["target_week"] == week)
                    & (moved["kind"] == "data_revision")]  # fmt: skip
    if row.empty:
        pytest.skip("the built store has no 15056BL W33 revision (other simulation seed)")
    edge = row.iloc[0]
    entered = str(edge["cycle"])
    cycles = [c.id for c in planning_cycles(CFG.cycles, CFG.model)]
    later = cycles[cycles.index(entered) + 1]
    first = cycles[cycles.index(entered) - 1]
    history = forecast_history(built_store, sku, week)
    for version in ("v1", "v2"):
        e = explain_change(built_store, sku, week, first, later, version)
        found = [(1 - 1 / (c.effect_ratio or 1.0), c.effect_cycle) for c in e.changes]
        assert found or version == "v2", "explain/change does not name the revision"
        if found:
            assert all(ec == entered for _, ec in found)
            assert all(eff == pytest.approx(edge["effect"], abs=1e-12) for eff, _ in found)
            text = explain_text(history, e)
            assert f"moved the {entered} forecast (where the change entered)" in text
            assert "moved this forecast" not in text
    e = explain_change(built_store, sku, week, first, entered, "v1")
    assert "moved this forecast" in explain_text(history, e)
