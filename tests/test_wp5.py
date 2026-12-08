"""WP5: explain/FVA goldens on the built store, the Cypher-only explainer on the fixture graph,
E3a scoring against a small synthetic ground truth, bootstrap helpers, experiment registration."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date

import numpy as np
import pandas as pd
import pytest
import relate

from forecasttrail.config import get_config
from forecasttrail.experiments.e2 import ablation_table
from forecasttrail.experiments.e3a import (
    injected_cases,
    organic_pairs,
    score_cases,
    summarize,
)
from forecasttrail.experiments.stats import diff_ratio_ci, mean_ci, ratio_ci, resample_counts
from forecasttrail.explain import (
    BASE_VALUE,
    ChangeReach,
    Explanation,
    change_descriptions,
    explain_pair,
    group_changes,
    rank_causes,
    week_readers,
)
from forecasttrail.graph import open_store, run_query
from forecasttrail.steps import EXPERIMENTS
from tests.fixtures.trail import load_fixture
from tests.goldens_wp5 import CASES, compute, golden_path

CFG = get_config()
C1, C2 = "2011-W30", "2011-W31"
PRICE = "Simulated: list price of 85123A raised 10%"
REVISION = "Simulated: week 2011-W29 sales of 22423 revised up 40%"
MODEL = "Simulated: model upgrade for 85123A"


@pytest.fixture
def writable_fixture() -> Iterator[relate.Connection]:
    """A fresh in-memory fixture graph that a test may change."""
    conn = open_store()
    load_fixture(conn)
    yield conn
    conn.close()


def _explainer(conn: relate.Connection):
    def explain(sku: str, week: str, c1: str, c2: str) -> Explanation:
        return explain_pair(conn, sku, week, c1, c2)

    return explain


# ---------------------------------------------------------------- explainer (fixture graph)


def test_rank_causes_orders_by_row_and_dedups() -> None:
    def ch(d: str, e: float | None = None) -> dict[str, object]:
        return {"description": d, "effect": e}  # ADR-0023 item shape

    rows = [
        {"driver": "price", "factor": 0.6, "changes": [ch("a", 0.2)]},
        {"driver": "OTHER", "factor": 1.2, "changes": []},
        {"driver": "lag_1", "factor": 1.1, "changes": [ch("b"), ch("a", 0.2), None]},
        {"driver": BASE_VALUE, "factor": 0.9, "changes": [ch("m", -0.1)]},
    ]
    causes = rank_causes(rows)
    assert [(c.change, c.driver, c.effect) for c in causes] == [
        ("a", "price", 0.2), ("b", "lag_1", None), ("m", BASE_VALUE, -0.1)
    ]  # fmt: skip
    assert rank_causes([{"driver": "OTHER", "factor": 1.0, "changes": []}]) == ()


def test_explainer_names_injected_causes(fixture_graph: relate.Connection) -> None:
    price = explain_pair(fixture_graph, "85123A", "2011-W32", C1, C2)
    assert price.top(1) == [PRICE] and price.causes[0].driver == "price"
    revision = explain_pair(fixture_graph, "22423", "2011-W32", C1, C2)
    assert revision.top(1) == [REVISION] and revision.causes[0].driver == "lag_1"


def test_explainer_silent_and_no_model_attribution_on_organic_pair(
    writable_fixture: relate.Connection,
) -> None:
    """85123A has no change booked in W30 -> W31 once the price change is removed: the explainer
    is silent and in particular gives no `model` (base_value) attribution, although the base
    value moved (+0.05)."""
    writable_fixture.execute("MATCH (c:Change {id: 'chg-2011-W31-price-85123A'}) DETACH DELETE c")
    rows = run_query(
        writable_fixture,
        "explain/change",
        {"sku": "85123A", "week": "2011-W32", "c1": C1, "c2": C2},
    )
    base = next(r for r in rows if r["driver"] == BASE_VALUE)
    assert base["factor"] != pytest.approx(1.0) and base["changes"] == []
    ex = explain_pair(writable_fixture, "85123A", "2011-W32", C1, C2)
    assert ex.silent and not any(c.driver == BASE_VALUE for c in ex.causes)


def test_model_change_is_found_through_base_value(writable_fixture: relate.Connection) -> None:
    run_query(writable_fixture, "fixture/changes", {"rows": [
        {"id": "chg-model", "kind": "model_bump", "cycle": C2, "description": MODEL,
         "injected": True, "source": "model", "skus": ["85123A"]},
    ]})  # fmt: skip
    ex = explain_pair(writable_fixture, "85123A", "2011-W32", C1, C2)
    assert [c.change for c in ex.causes] == [PRICE, MODEL]  # price |-0.45| > base |0.05|
    assert ex.causes[1].driver == BASE_VALUE
    # outside the window (c2 = W30 is not after c1) nothing is matched
    assert run_query(writable_fixture, "explain/change",
                     {"sku": "85123A", "week": "2011-W32", "c1": C2, "c2": C1}) == []  # fmt: skip


def test_horizon_driver_is_never_ranked(writable_fixture: relate.Connection) -> None:
    """A huge horizon delta (REVISES pairs always differ in horizon) must not take a top slot."""
    run_query(writable_fixture, "fixture/drivers", {"rows": [{"name": "horizon",
                                                             "sources": ["model"]}]})  # fmt: skip
    run_query(writable_fixture, "fixture/driven_by", {"rows": [
        {"id": "85123A:2011-W30:2011-W32", "driver": "horizon", "shap": 1.0, "rank": 7,
         "feature_value": 2.0},
        {"id": "85123A:2011-W31:2011-W32", "driver": "horizon", "shap": -1.0, "rank": 7,
         "feature_value": 1.0},
    ]})  # fmt: skip
    rows = run_query(
        writable_fixture,
        "explain/change",
        {"sku": "85123A", "week": "2011-W32", "c1": C1, "c2": C2},
    )
    assert [r["driver"] for r in rows] == ["price", "lag_1", "rolling_4", BASE_VALUE]


def test_driver_with_unchanged_input_carries_no_change(writable_fixture: relate.Connection) -> None:
    """lag_1 has the same feature value in both forecasts of 22423 (fixture: last known week of
    each cycle differs, so make them equal): the revision can then not be attributed through it,
    only through rolling_4, whose input moved."""
    writable_fixture.execute(
        "MATCH (:Forecast {id: '22423:2011-W30:2011-W32'})-[x:DRIVEN_BY]->(:Driver {name: 'lag_1'}) "
        "MATCH (:Forecast {id: '22423:2011-W31:2011-W32'})-[y:DRIVEN_BY]->(:Driver {name: 'lag_1'}) "
        "SET x.feature_value = 5.0, y.feature_value = 5.0"
    )
    writable_fixture.execute(
        "MATCH (:Forecast {id: '22423:2011-W30:2011-W32'})-[x:DRIVEN_BY]->(:Driver {name: 'rolling_4'}) "
        "SET x.feature_value = 4.0"
    )
    rows = {r["driver"]: r for r in run_query(
        writable_fixture, "explain/change", {"sku": "22423", "week": "2011-W32", "c1": C1, "c2": C2}
    )}  # fmt: skip
    assert rows["lag_1"]["changes"] == [] and rows["lag_1"]["source"] == "sales_history"
    assert change_descriptions(rows["rolling_4"]) == [REVISION]


def test_explain_history_is_statistical_only(fixture_graph: relate.Connection) -> None:
    assert run_query(fixture_graph, "explain/history", {"sku": "23300", "week": "2011-W29"}) == []


# ---------------------------------------------------------------- E3a scoring


def _ground_truth(rows: list[dict]) -> pd.DataFrame:
    cols = ["id", "cycle", "sku", "kind", "magnitude", "expected_driver", "description", "weeks",
            "injected"]  # fmt: skip
    return pd.DataFrame(rows, columns=pd.Index(cols))


def test_e3a_scoring_on_synthetic_ground_truth(fixture_graph: relate.Connection) -> None:
    """Ground truth: the price change of 85123A at W31, a model change at W30 (first cycle, so
    unscoreable) and a fake revision of 22423 at W31 whose description the graph does not hold.
    Cases are the 3 target weeks forecast in both W30 and W31 (W32..W34)."""
    gt = _ground_truth([
        {"id": "p", "cycle": C2, "sku": "85123A", "kind": "price_change", "magnitude": 0.1,
         "expected_driver": "price", "description": PRICE, "weeks": 0, "injected": True},
        {"id": "r", "cycle": C2, "sku": "22423", "kind": "data_revision", "magnitude": 0.4,
         "expected_driver": "lag_1|rolling_4", "description": "not in the graph", "weeks": 1,
         "injected": True},
        {"id": "m", "cycle": C1, "sku": "", "kind": "model_bump", "magnitude": None,
         "expected_driver": "OTHER", "description": "bump", "weeks": 0, "injected": True},
    ])  # fmt: skip
    cases, unscoreable = injected_cases(gt, [C1, C2], ["22423", "85123A"], [1, 2, 3, 4])
    assert list(unscoreable["id"]) == ["m"]
    assert sorted(cases["week"].unique()) == ["2011-W32", "2011-W33", "2011-W34"]
    scored = score_cases(cases, _explainer(fixture_graph))
    price = scored.loc[scored["unit"] == "p"]
    assert price["top1"].all() and price["top3"].all() and price["via_expected"].all()
    rev = scored.loc[scored["unit"] == "r"]
    assert not rev["top3"].any()  # the explainer names the graph's revision, not this one
    assert (rev["first_cause"] == REVISION).all()
    cfg = CFG.eval.model_copy(update={"bootstrap_resamples": 200})
    table = summarize(scored, unscoreable, cfg).set_index("group")
    assert table.loc["price_change", "top1"] == 1.0
    assert table.loc["data_revision", "top3"] == 0.0
    assert table.loc["injected_sku", "top1"] == 0.5
    assert table.loc["price_change", "top1_lo"] <= 1.0 <= table.loc["price_change", "top1_hi"]


def test_e3a_organic_pairs_and_false_attribution(fixture_graph: relate.Connection) -> None:
    """With an empty ground truth both SKUs' W30 -> W31 revisions count as organic; the graph's
    changes are then named for every pair, so the false-attribution rate is 1. A model change
    at W31 removes the whole transition from the organic set."""
    forecasts = _fixture_forecasts(fixture_graph)
    ev = CFG.eval.model_copy(update={"e3a_min_organic_change": 0.0, "bootstrap_resamples": 200})
    empty = _ground_truth([])
    organic = organic_pairs(forecasts, empty, [C1, C2], ev)
    assert len(organic) == 6  # 2 SKUs x 3 target weeks
    scored = score_cases(organic, _explainer(fixture_graph))
    table = summarize(scored, empty, ev).set_index("group")
    assert table.loc["organic", "false_attribution"] == 1.0
    assert table.loc["organic", "model_attribution"] == 0.0
    bump = _ground_truth([{"id": "m", "cycle": C2, "sku": "", "kind": "model_bump",
                           "magnitude": None, "expected_driver": "OTHER", "description": "b",
                           "weeks": 0, "injected": True}])  # fmt: skip
    assert organic_pairs(forecasts, bump, [C1, C2], ev).empty


def _fixture_forecasts(conn: relate.Connection) -> pd.DataFrame:
    rows = conn.execute(
        "MATCH (f:Forecast {kind: 'statistical'}) "
        "RETURN f.sku AS sku, f.cycle AS cycle, f.target_week AS target_week, f.value AS value"
    ).data()
    return pd.DataFrame([dict(r) for r in rows])


# ---------------------------------------------------------------- stats, E2


def test_bootstrap_is_seeded_and_brackets_the_point() -> None:
    a = resample_counts(20, 300, 1)
    assert np.array_equal(a, resample_counts(20, 300, 1))
    assert (a.sum(axis=1) == 20).all()
    x = np.arange(20, dtype=float)
    ci = mean_ci(x, a, 0.95)
    assert ci.lo < ci.value < ci.hi and ci.value == pytest.approx(9.5)
    r = ratio_ci(x, np.full(20, 2.0), a, 0.95)
    assert r.value == pytest.approx(9.5 / 2)
    d = diff_ratio_ci(x, np.ones(20), x, np.ones(20), a, 0.95)
    assert (d.value, d.lo, d.hi) == (0.0, 0.0, 0.0)


def test_ablation_table_sign_and_blocks() -> None:
    rows = [(s, c, h) for s in ("a", "b", "c") for c in ("W1", "W2") for h in (1, 2)]
    base = pd.DataFrame(rows, columns=pd.Index(["sku", "cycle", "horizon"])).assign(actual=10.0)
    with_ = base.assign(forecast=11.0)  # |e| = 1
    without = base.assign(forecast=13.0)  # |e| = 3
    t = ablation_table(with_, without, 200, 0, 0.95).set_index("horizon")
    assert t.loc["all", "d_wape"] == pytest.approx(0.2)  # 0.3 - 0.1: the feature helps
    assert t.loc["all", "d_wape_lo"] == pytest.approx(0.2) == t.loc["all", "d_wape_hi"]
    with pytest.raises(ValueError, match=r"one-to-one|different rows"):
        ablation_table(with_, without.iloc[:-1], 10, 0, 0.95)


# ---------------------------------------------------------------- registration, report


def test_wp5_experiments_are_registered() -> None:
    names = EXPERIMENTS.available(llm=False)
    for name in ("e1", "e2", "e3a", "fva"):
        assert name in names
        fn = EXPERIMENTS.get(name)
        assert fn.__module__ == f"forecasttrail.experiments.{name}"


def test_eval_settings() -> None:
    ev = CFG.eval
    assert ev.bootstrap_resamples >= 1000 and 0 < ev.ci_level < 1
    assert ev.e2_ablate == "theme_momentum"


def test_report_renders_wp5_sections(tmp_path) -> None:
    from forecasttrail.steps import write_report  # noqa: PLC0415

    results = tmp_path / "results"
    results.mkdir()
    pd.DataFrame([{"horizon": "all", "n": 4, "wape_with": 0.5, "wape_without": 0.6,
                   "d_wape": 0.1, "d_wape_lo": 0.05, "d_wape_hi": 0.15,
                   "ablated": "theme_momentum", "bootstrap_resamples": 100,
                   "ci_level": 0.95}]).to_csv(results / "e2.csv", index=False)  # fmt: skip
    text = write_report(results, tmp_path / "report.md").read_text()
    assert "| e2 | `results/e2.csv` | 1 |" in text
    assert "## E2" in text and "0.1000 [0.0500, 0.1500]" in text


# ---------------------------------------------------------------- goldens (built store)


def _approx(got: object, want: object) -> None:
    if isinstance(want, dict):
        assert isinstance(got, dict) and set(got) == set(want)
        for k in want:
            _approx(got[k], want[k])
    elif isinstance(want, list):
        assert isinstance(got, list) and len(got) == len(want)
        for a, b in zip(got, want, strict=True):
            _approx(a, b)
    elif isinstance(want, float):
        assert got == pytest.approx(want, abs=1e-6)
    else:
        assert got == want


@pytest.mark.parametrize("name", sorted(CASES))
def test_built_store_wp5_goldens(built_store: relate.Connection, name: str) -> None:
    """queries/golden/{explain,fva}_*.json on the built track-A store (cycles + simulation)."""
    if not run_query(built_store, "sim/planners"):
        pytest.skip("no simulation in the built store (run `ft build --step simulation`)")
    want = json.loads(golden_path(name).read_text(encoding="utf-8"))
    _approx(compute(built_store, name), want)


def test_built_store_fva_counts_every_override(built_store: relate.Connection) -> None:
    rows = run_query(built_store, "fva/by_planner")
    if not rows:
        pytest.skip("no simulation in the built store")
    assert sum(r["n"] for r in rows) == 192 and {r["n"] for r in rows} == {48}


def test_built_store_organic_pair_has_no_model_attribution(built_store: relate.Connection) -> None:
    """Outside the model_bump window no pair is attributed to the model."""
    if not run_query(built_store, "sim/planners"):
        pytest.skip("no simulation in the built store")
    ex = explain_pair(built_store, "20961", "2011-W32", "2011-W30", "2011-W31")
    assert ex.silent
    bump = explain_pair(built_store, "20961", "2011-W36", "2011-W34", "2011-W35")
    assert [c.driver for c in bump.causes] == [BASE_VALUE]


def test_wp5_golden_files_end_with_a_newline() -> None:
    for name in CASES:
        assert golden_path(name).read_bytes().endswith(b"\n"), name


def test_week_ids_are_iso_strings_in_cases() -> None:
    for _, params in CASES.values():
        for key in ("week", "c1", "c2"):
            if key in params:
                y, w = params[key].split("-W")
                assert date.fromisocalendar(int(y), int(w), 1)


# ---------------------------------------------------------------- round 2: decoys, strata (ADR-0020)


def test_decoy_offset_must_avoid_every_feature_window() -> None:
    from forecasttrail.experiments.e3a import decoy_offset_ok  # noqa: PLC0415

    m, hs = CFG.model, CFG.cycles.horizons
    assert decoy_offset_ok(CFG.eval.e3a_decoy_revision_offset, m, hs)
    assert not decoy_offset_ok(max(m.rolling_windows) - 1, m, hs)  # inside rolling_12
    assert not decoy_offset_ok(m.season_length - 2, m, hs)  # lag_52 week of horizon 1


def _candidates() -> pd.DataFrame:
    rows = [
        (f"S{i}", f"2011-W{w}", f"2011-W{w - 1}", f"2011-W{w - 2}", 0.2)
        for i in range(8)
        for w in (33, 34)
    ]
    return pd.DataFrame(rows, columns=pd.Index(["sku", "week", "c2", "c1", "log_change"]))


def test_make_decoys_is_seeded_with_distinct_skus() -> None:
    from forecasttrail.experiments.e3a import decoy_cases, make_decoys  # noqa: PLC0415

    ev = CFG.eval.model_copy(update={"e3a_decoys_per_kind": 3})
    a = make_decoys(_candidates(), ev, CFG.simulation)
    pd.testing.assert_frame_equal(a, make_decoys(_candidates(), ev, CFG.simulation))
    assert a["kind"].value_counts().to_dict() == {"price_change": 3, "data_revision": 3}
    assert a["sku"].is_unique
    assert bool(a["decoy"].all()) and bool(a["injected"].all())
    price = a.loc[a["kind"] == "price_change"]
    assert (price["magnitude"] == 0.0).all() and (price["source"] == "price_list").all()
    rev = a.loc[a["kind"] == "data_revision"]
    lo, hi = CFG.simulation.revision_range
    assert rev["magnitude"].between(lo, hi).all() and (rev["source"] == "sales_history").all()
    cases = decoy_cases(a, _candidates())
    assert set(cases["unit"]) == set(a["id"]) and (cases["description"] != "").all()


def test_decoys_are_written_only_into_a_scratch_copy(tmp_path) -> None:
    from forecasttrail.experiments.e3a import (  # noqa: PLC0415
        _write_decoys,
        assert_no_decoys,
        scratch_store,
    )
    from tests.fixtures.trail import write_fixture_store  # noqa: PLC0415

    src = write_fixture_store(tmp_path / "src")
    decoys = pd.DataFrame([{"id": "decoy:x", "kind": "price_change", "cycle": C2,
                            "sku": "85123A", "magnitude": 0.0, "description": "d",
                            "source": "price_list"}])  # fmt: skip
    with scratch_store(src, tmp_path / "tmp", [src]) as scratch:
        assert scratch != src and _write_decoys(scratch, decoys) == 1
        conn = open_store(scratch, read_only=True)
        try:
            ex = explain_pair(conn, "85123A", "2011-W32", C1, C2)
        finally:
            conn.close()
        assert "d" in ex.top(3)  # the decoy rides on the moved price driver
        conn = open_store(scratch, read_only=True)
        try:  # E3a refuses to read a store that holds decoys
            with pytest.raises(RuntimeError, match="decoy changes"):
                assert_no_decoys(conn)
        finally:
            conn.close()
    assert not scratch.exists()
    conn = open_store(src, read_only=True)
    try:
        assert run_query(conn, "eval/decoy_count") == [{"n": 0}]
        assert_no_decoys(conn)  # the source is unmodified
    finally:
        conn.close()


def test_built_store_has_no_decoys(built_store: relate.Connection) -> None:
    assert run_query(built_store, "eval/decoy_count") == [{"n": 0}]


def test_stratify_and_decoy_summary() -> None:
    from forecasttrail.experiments.e3a import decoy_summary, stratify  # noqa: PLC0415

    ev = CFG.eval.model_copy(update={"bootstrap_resamples": 200, "e3a_effect_threshold": 0.05})
    base = {"via_expected": True, "n_causes": 1, "model_cause": False}
    scored = pd.DataFrame([
        {"group": "price_change", "unit": "p1", "top1": True, "top3": True, "effect": 0.2, **base},
        {"group": "price_change", "unit": "p1", "top1": False, "top3": False, "effect": 0.01,
         **base},
        {"group": "price_change", "unit": "p2", "top1": False, "top3": False, "effect": -0.03,
         **base},
        {"group": "data_revision", "unit": "r1", "top1": True, "top3": True, "effect": -0.1,
         **base},
        {"group": "model_bump", "unit": "m:a", "top1": True, "top3": True, "effect": 0.3, **base},
    ])  # fmt: skip
    t = stratify(scored, ev).set_index(["group", "stratum"])
    assert t.loc[("price_change", "|effect| > 0.05"), "top1"] == 1.0
    assert t.loc[("price_change", "|effect| <= 0.05"), "top1"] == 0.0
    assert t.loc[("price_change", "|effect| <= 0.05"), "n_units"] == 2
    assert t.loc[("injected_sku", "|effect| > 0.05"), "n_units"] == 2
    dec = pd.DataFrame([
        {"group": "decoy_price_change", "unit": "d1", "top1": True, "top3": True, **base},
        {"group": "decoy_data_revision", "unit": "d2", "top1": False, "top3": False, **base},
    ])  # fmt: skip
    d = decoy_summary(dec, ev).set_index("group")
    assert d.loc["decoys", "top1"] == 0.5 and d.loc["decoy_price_change", "top3"] == 1.0
    assert d.loc["decoy_data_revision", "top1"] == 0.0
    assert d.loc["decoy_data_revision", "top1_upper"] == pytest.approx(-np.log(0.05) / 1)


def test_attach_effects_requires_every_pair() -> None:
    from forecasttrail.experiments.e3a import attach_effects  # noqa: PLC0415

    cases = pd.DataFrame([{"change_id": "c", "sku": "A", "week": "2011-W32"}])
    eff = pd.DataFrame(columns=pd.Index(["change_id", "kind", "sku", "target_week", "value",
                                         "value_cf", "effect"]))  # fmt: skip
    with pytest.raises(RuntimeError, match="no counterfactual effect"):
        attach_effects(cases, eff)


def test_group_changes_lists_each_change_once() -> None:
    """explain_change presentation: each change once, in cause order, with every driver row
    naming it; reads_changed_weeks from the lineage rows, None on base_value (model change)."""

    def ch(d: str, e: float | None = None) -> dict[str, object]:
        return {"description": d, "effect": e}

    rows = [
        {"driver": "lag_1", "factor": 1.1, "changes": [ch("a", 0.2), ch("b")]},
        {"driver": "price", "factor": 0.6, "changes": [ch("a", 0.2)]},
        {"driver": BASE_VALUE, "factor": 0.9, "changes": [ch("m", -0.1)]},
    ]
    got = group_changes(rows, {"a": {"price"}})
    assert [g.item.description for g in got] == ["a", "m", "b"]
    assert [(r.driver, r.reads_changed_weeks) for r in got[0].reached_via] == [
        ("price", True), ("lag_1", False)
    ]  # fmt: skip
    assert got[1].reached_via == (ChangeReach(BASE_VALUE, 0.9, None),)
    # readers first even below a larger non-reader
    flipped = group_changes(rows, {"a": {"lag_1"}})
    assert [(r.driver, r.reads_changed_weeks) for r in flipped[0].reached_via] == [
        ("lag_1", True), ("price", False)
    ]  # fmt: skip
    assert got[0].item.effect == 0.2


def test_week_readers_use_the_driver_read_windows() -> None:
    """ADR-0022 windows for c2 = 2011-W31 (L = 2011-W30), target 2011-W32 (horizon 1): rolling_4
    reads W27..W30, lag_1 reads W30, lag_52 reads target - 52; sku_age has no window."""
    reads = [
        {"name": "lag_1", "read_anchor": "origin", "read_from": 0, "read_to": 0},
        {"name": "rolling_4", "read_anchor": "origin", "read_from": -3, "read_to": 0},
        {"name": "lag_52", "read_anchor": "target", "read_from": -52, "read_to": -52},
        {"name": "sku_age", "read_anchor": None, "read_from": None, "read_to": None},
    ]
    alters = [
        {"description": "rev", "horizon": 1, "weeks": ["2011-W29"]},
        {"description": "late", "horizon": 1, "weeks": ["2011-W30"]},
        {"description": "seasonal", "horizon": 1, "weeks": ["2010-W32"]},
        {"description": "bump", "horizon": 1, "weeks": []},
    ]
    assert week_readers(alters, reads, "2011-W31") == {
        "rev": {"rolling_4"},
        "late": {"rolling_4", "lag_1"},
        "seasonal": {"lag_52"},
        "bump": set(),
    }
