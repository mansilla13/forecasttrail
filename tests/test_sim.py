"""WP4: SIMULATED injected changes and planner personas.

Acceptance (design doc): every injected change is in the graph and in changes.csv; a seeded
rerun gives identical output. Plan: seeded determinism, counts per cycle match config, every
simulated node labeled, apply_changes only touches its cycle (and later, as intended).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import relate
from pandas.testing import assert_frame_equal

from forecasttrail.config import ProjectConfig, SimulationCfg, get_config
from forecasttrail.forecast.calendar import planning_cycles, week_monday, week_plus
from forecasttrail.forecast.cycles import cycle_features, split_weekly
from forecasttrail.forecast.features import elevated_season
from forecasttrail.forecast.model import forecast
from forecasttrail.forecast.step import run_cycles
from forecasttrail.graph import RetryStats, run_query
from forecasttrail.graph.build import BaseFrames
from forecasttrail.ingest.pipeline import output_paths
from forecasttrail.sim import (
    CHANGE_COLUMNS,
    OVERRIDE_COLUMNS,
    apply_changes,
    christmas_lines,
    informed_candidates,
    model_for_cycle,
    no_changes,
    override_fva,
    persona_overrides,
    plan_changes,
    planners,
    stockout_drops,
)
from forecasttrail.sim.step import (
    CHANGES_CSV,
    OVERRIDES_CSV,
    check_simulation,
    read_changes_csv,
    run_simulation,
)
from tests.fixtures.plugin_track_a import ForecastInputs

StoreFactory = Callable[[BaseFrames | None], relate.Connection]
CFG = get_config()
SIM = CFG.simulation
CYCLES = [c.id for c in planning_cycles(CFG.cycles, CFG.model)]
SKUS = [f"S{i:03d}" for i in range(60)]


# ---------------------------------------------------------------- plan_changes


def test_plan_changes_seeded_and_counts_per_cycle_match_config() -> None:
    a = plan_changes(SKUS, CYCLES, SIM)
    assert_frame_equal(a, plan_changes(SKUS, CYCLES, SIM))  # same seed -> identical plan
    other = plan_changes(SKUS, CYCLES, SIM.model_copy(update={"seed": SIM.seed + 1}))
    assert not a.equals(other)
    assert tuple(a.columns) == CHANGE_COLUMNS
    assert a["id"].is_unique
    for n, cycle in enumerate(CYCLES, start=1):
        c = a.loc[a["cycle"] == cycle]
        kinds = c["kind"].value_counts().to_dict()
        assert kinds.get("data_revision", 0) == SIM.data_revisions_per_cycle
        assert kinds.get("price_change", 0) == SIM.price_changes_per_cycle
        assert kinds.get("model_bump", 0) == (1 if n == SIM.model_bump_cycle else 0)
        data = c.loc[c["kind"] != "model_bump", "sku"]
        assert data.is_unique and data.isin(SKUS).all()  # forecast set, distinct within a cycle
    data = a.loc[a["kind"] != "model_bump"]
    assert data["sku"].is_unique  # 60 SKUs >= 48 changes: never reused across cycles
    rev = a.loc[a["kind"] == "data_revision"]
    lo, hi = SIM.revision_range
    assert rev["magnitude"].between(lo, hi).all()
    assert rev["weeks"].between(*SIM.revision_weeks).all()
    assert set(a.loc[a["kind"] == "price_change", "magnitude"]) <= set(SIM.price_deltas)
    bump = a.loc[a["kind"] == "model_bump"]
    assert bump["sku"].tolist() == [""] and bump["magnitude"].isna().all()
    expected = {"data_revision": "lag_1|rolling_4", "price_change": "price", "model_bump": "OTHER"}
    assert a["expected_driver"].tolist() == [expected[k] for k in a["kind"]]
    assert a["description"].str.startswith("Simulated: ").all()  # labeled as simulated
    assert (a["injected"] == True).all()  # noqa: E712


def test_plan_changes_revision_picks_skus_that_sold_in_the_revised_weeks() -> None:
    cycle = CYCLES[0]
    last = week_monday(cycle) - timedelta(weeks=1)
    weeks = [pd.Timestamp(last - timedelta(weeks=i)) for i in range(4)]
    sold = ["S000", "S001", "S002"]
    sales = pd.DataFrame(
        [{"sku": s, "week_start": w, "qty": 5 if s in sold else 0} for s in SKUS for w in weeks]
    )
    plan = plan_changes(SKUS, [cycle], SIM, sales=sales)
    assert set(plan.loc[plan["kind"] == "data_revision", "sku"]) <= set(sold)


def test_plan_changes_does_not_depend_on_later_cycles() -> None:
    """A cycle's picks depend only on the cycles up to it (sequential draws)."""
    full = plan_changes(SKUS, CYCLES, SIM)
    head = plan_changes(SKUS, CYCLES[:3], SIM)
    assert_frame_equal(head, full.loc[full["cycle"].isin(CYCLES[:3])].reset_index(drop=True))


# ---------------------------------------------------------------- apply_changes


def _frames() -> tuple[pd.DataFrame, pd.DataFrame]:
    weeks = pd.date_range(
        pd.Timestamp(week_monday(CYCLES[0])) - timedelta(weeks=6), periods=12, freq="W-MON"
    )
    sales = pd.DataFrame(
        [
            {"sku": s, "week_start": w, "qty": 10 + i}
            for s in ("a", "b")
            for i, w in enumerate(weeks)
        ]
    )
    prices = pd.DataFrame(
        [{"sku": s, "week_start": w, "price": 2.0} for s in ("a", "b") for w in weeks]
    )
    return sales, prices


def _plan(c: str) -> pd.DataFrame:
    rows = [
        {"id": "r", "cycle": c, "sku": "a", "kind": "data_revision", "magnitude": 0.5, "weeks": 2},
        {"id": "p", "cycle": c, "sku": "b", "kind": "price_change", "magnitude": -0.15, "weeks": 0},
        {"id": "m", "cycle": c, "sku": "", "kind": "model_bump", "magnitude": None, "weeks": 0},
    ]
    df = pd.DataFrame(rows)
    df["expected_driver"], df["description"], df["injected"] = "x", "Simulated: x", True
    return pd.DataFrame(df[list(CHANGE_COLUMNS)])


def test_apply_changes_only_touches_its_cycle_and_later() -> None:
    sales, prices = _frames()
    s0, p0 = sales.copy(), prices.copy()
    c1, c2, c3 = CYCLES[0], CYCLES[1], CYCLES[2]
    plan = _plan(c2)

    # before the change's cycle: unchanged
    s, p = apply_changes(sales, prices, plan, c1)
    assert_frame_equal(s, s0)
    assert_frame_equal(p, p0)

    # at its cycle: exactly the last 2 known weeks of SKU a revised (+50%, rounded), and SKU b's
    # price from the last known week on
    last = pd.Timestamp(week_monday(c2) - timedelta(weeks=1))
    s, p = apply_changes(sales, prices, plan, c2)
    hit = (sales["sku"] == "a") & sales["week_start"].between(last - timedelta(weeks=1), last)
    assert hit.sum() == 2
    np.testing.assert_array_equal(s.loc[hit, "qty"], np.rint(s0.loc[hit, "qty"] * 1.5))
    assert_frame_equal(s.loc[~hit], s0.loc[~hit])
    assert s["qty"].dtype == s0["qty"].dtype
    phit = (prices["sku"] == "b") & (prices["week_start"] >= last)
    np.testing.assert_allclose(p.loc[phit, "price"], 2.0 * 0.85)
    assert_frame_equal(p.loc[~phit], p0.loc[~phit])

    # later cycles: the revision stays in history (same weeks, not re-applied), price persists
    s3, p3 = apply_changes(sales, prices, plan, c3)
    assert_frame_equal(s3, s)
    assert_frame_equal(p3, p)
    # the inputs are never modified
    assert_frame_equal(sales, s0)
    assert_frame_equal(prices, p0)


def test_apply_changes_passes_empty_frame_through() -> None:
    sales, prices = _frames()
    s, p = apply_changes(sales, prices, no_changes(), CYCLES[0])
    assert s is sales and p is prices


def test_model_for_cycle_bumps_from_its_cycle_on() -> None:
    plan = _plan(CYCLES[1])
    assert model_for_cycle(CFG.model, plan, CYCLES[0], SIM) is CFG.model
    for c in CYCLES[1:3]:
        m = model_for_cycle(CFG.model, plan, c, SIM)
        assert m.version == SIM.model_bump_version != CFG.model.version
        for k, v in SIM.model_bump_params.items():
            assert getattr(m, k) == v
        assert (m.lags, m.rolling_windows) == (CFG.model.lags, CFG.model.rolling_windows)
    bad = SIM.model_copy(update={"model_bump_params": {"lags": 3}})
    with pytest.raises(ValueError, match="model_bump_params"):
        model_for_cycle(CFG.model, plan, CYCLES[1], bad)


# ---------------------------------------------------------------- personas


def _persona_frame(cycle: str) -> pd.DataFrame:
    rows = []
    for i, sku in enumerate(SKUS[:20]):
        for h in (1, 2, 3, 4):
            target = week_plus(cycle, h)
            rows.append(
                {
                    "id": f"{sku}:{cycle}:{target}",
                    "sku": sku,
                    "cycle": cycle,
                    "target_week": target,
                    "horizon": h,
                    "value": 10.0 + i,
                    "christmas_line": i < 3,
                    "drop_prior": 40.0 if 3 <= i < 6 else np.nan,
                    "actual": (10.0 + i) * (3.0 if 6 <= i < 10 else 1.0),
                }
            )
    return pd.DataFrame(rows)


def test_persona_overrides_seeded_and_follow_the_personas() -> None:
    fc = pd.concat([_persona_frame(c) for c in CYCLES[:3]], ignore_index=True)
    a = pd.concat([persona_overrides(fc, c, SIM) for c in CYCLES[:3]], ignore_index=True)
    b = pd.concat([persona_overrides(fc, c, SIM) for c in CYCLES[:3]], ignore_index=True)
    assert_frame_equal(a, b)  # seeded
    other = SIM.model_copy(update={"seed": SIM.seed + 1})
    assert not a.equals(persona_overrides(fc, CYCLES[0], other))
    assert tuple(a.columns) == OVERRIDE_COLUMNS
    assert a["id"].is_unique and a["forecast_id"].is_unique  # one override per forecast
    assert (a["id"] == "ovr:" + a["planner"] + ":" + a["forecast_id"]).all()
    assert set(a["forecast_id"]) <= set(fc["id"])
    assert (a["simulated"] == True).all()  # noqa: E712
    assert a["reason"].str.startswith("Simulated: ").all()
    assert a["persona"].str.startswith("simulated").all()
    counts = a.groupby(["cycle", "planner"]).size()
    assert (counts == SIM.overrides_per_planner).all()
    assert len(counts) == 4 * 3
    by = {p: a.loc[a["planner"] == p] for p in a["planner"].unique()}
    xmas = by["christmas_booster"]
    assert xmas["sku"].isin(SKUS[:3]).all() and (xmas["delta_pct"] == SIM.christmas_uplift).all()
    fix = by["stockout_fixer"]
    assert fix["sku"].isin(SKUS[3:6]).all()
    assert ((fix["delta_pct"] > 0) & (fix["delta_pct"] <= SIM.stockout_max_delta)).all()
    assert set(by["random_tweaker"]["delta_pct"].abs()) == {SIM.random_delta}
    informed = by["informed_planner"]
    assert informed["sku"].isin(SKUS[6:10]).all()  # only forecasts the actual beat by >= 50%
    assert (informed["delta_pct"] > 0).all()
    assert "positive FVA by construction" in informed["persona"].iloc[0]
    # adding informed_planner (drawn last) leaves the three design personas' picks unchanged
    three = a.loc[a["planner"] != "informed_planner"]
    no_info = fc.assign(actual=0.0)
    c = pd.concat([persona_overrides(no_info, x, SIM) for x in CYCLES[:3]], ignore_index=True)
    assert_frame_equal(three.reset_index(drop=True), c)
    # FVA (missing SOLD = 0): the informed planner helps by construction
    fva = override_fva(a, fc).set_index("planner")
    assert fva.loc["informed_planner", "fva"] > 0
    assert int(fva["n"].sum()) == len(a)
    assert informed_candidates(fc, SIM) == 4 * 4 * 3


def test_planners_are_labeled_simulated() -> None:
    people = planners(SIM)
    assert len(people) == 4 and len({p.name for p in people}) == 4
    assert all(p.persona.startswith("simulated") for p in people)
    assert all(p.reason.startswith("Simulated:") for p in people)


def test_stockout_drops_and_christmas_lines() -> None:
    cycle = CYCLES[0]
    last = pd.Timestamp(week_monday(cycle) - timedelta(weeks=1))
    weeks = [last - timedelta(weeks=i) for i in range(SIM.stockout_window + 1)]
    sales = pd.DataFrame(
        [
            {"sku": s, "week_start": w, "qty": (q_last if w == last else 50)}
            for s, q_last in (("drop", 2), ("fine", 45), ("ok", 50))
            for w in weeks
        ]
    )
    drops = stockout_drops(sales, ["drop", "fine", "ok"], cycle, SIM)
    assert drops.to_dict() == {"drop": 50.0}

    year = 2010
    days = pd.date_range("2010-01-04", "2010-12-27", freq="W-MON")
    wk = days.isocalendar().week.to_numpy()
    lo, hi = CFG.model.christmas_weeks
    rows = []
    for d, w in zip(days, wk, strict=True):
        rows.append({"sku": "season", "week_start": d, "qty": 40 if lo <= w <= hi else 5})
        rows.append({"sku": "flat", "week_start": d, "qty": 10})
    lines = christmas_lines(
        pd.DataFrame(rows),
        ["season", "flat", "tag"],
        ["tag"],
        year,
        (lo, hi),
        SIM.christmas_line_ratio,
    )
    assert lines == {"season", "tag"}


# ---------------------------------------------------------------- christmas_weeks (WP3 note 3)


def test_elevated_season_longest_run_above_first_half() -> None:
    days = pd.date_range("2010-01-04", "2010-12-27", freq="W-MON")
    wk = days.isocalendar().week.to_numpy()
    qty = np.where((wk >= 40) & (wk <= 47), 300, 100)
    sales = pd.DataFrame({"sku": "a", "week_start": days, "qty": qty})
    assert elevated_season(sales, ["a"], 2010, 1, 26) == (40, 47)


def test_christmas_weeks_derived_from_2010_only() -> None:
    """settings.model.christmas_weeks = elevated_season of the forecast set in 2010 (the year
    before the first cycle; no 2011 data): centred 5-week mean > every first-half-year level."""
    paths = output_paths(CFG.paths.processed_dir)
    if not paths["weekly_sales"].is_file():
        pytest.skip("no processed data (run `ft ingest`)")
    sales, _ = split_weekly(pd.read_parquet(paths["weekly_sales"]))
    skus = pd.read_parquet(paths["forecast_set"])["sku"].astype(str).tolist()
    year = planning_cycles(CFG.cycles, CFG.model)[0].as_of.year - 1
    sales = sales.loc[sales["week_start"] < pd.Timestamp(year + 1, 1, 1)]  # nothing after 2010
    m = CFG.model
    window, baseline = m.christmas_derivation_window, m.christmas_derivation_baseline_weeks
    assert elevated_season(sales, skus, year, window, baseline) == tuple(m.christmas_weeks)


# ---------------------------------------------------------------- store (fixture slice)


def _sim_cfg(inp: ForecastInputs) -> ProjectConfig:
    """Fixture settings with the model bump inside the slice's cycles."""
    sim: SimulationCfg = inp.cfg.simulation.model_copy(update={"model_bump_cycle": 2})
    return inp.cfg.model_copy(update={"simulation": sim})


def _snapshot(conn: relate.Connection) -> dict[str, object]:
    return {
        q: run_query(conn, q)
        for q in ("sim/changes", "sim/overrides", "sim/planners", "meta/rel_counts", "meta/counts")
    }


def test_simulation_end_to_end_and_seeded_rerun_identical(
    forecast_inputs: ForecastInputs, forecast_store: StoreFactory, tmp_path: Path
) -> None:
    """Cycles with the plan applied, then the simulation step twice: identical graph and CSVs;
    every change in graph and CSV (and vice versa); everything labeled simulated; the model
    bump changes model_version from its cycle on; rerunning cycles adds no duplicate edges."""
    inp = forecast_inputs
    cfg = _sim_cfg(inp)
    conn = forecast_store(None)
    stats = RetryStats()
    plan, results = run_cycles(conn, cfg, inp.sales, inp.prices, inp.skus, stats)
    versions = [r.cycle.model_version for r in results]
    assert versions[0] != versions[1] == versions[2]  # bump in cycle 2, persists
    summary = pd.DataFrame(run_query(conn, "forecast/cycle_summary"))
    assert summary["model_version"].tolist() == versions

    rels = run_query(conn, "meta/rel_counts")
    run_cycles(conn, cfg, inp.sales, inp.prices, inp.skus, stats)  # replace-safe cycles
    assert run_query(conn, "meta/rel_counts") == rels

    a, b = tmp_path / "a", tmp_path / "b"
    res = run_simulation(conn, inp.sales, inp.prices, inp.skus, cfg, a, stats)
    assert_frame_equal(res.changes, plan)  # the simulation step re-plans the cycles' plan
    first = _snapshot(conn)
    run_simulation(conn, inp.sales, inp.prices, inp.skus, cfg, b, stats)
    assert _snapshot(conn) == first  # identical graph
    for name in (CHANGES_CSV, OVERRIDES_CSV):
        assert (a / name).read_bytes() == (b / name).read_bytes()  # identical CSVs

    check = check_simulation(conn, a)
    assert check.ok, check
    graph = pd.DataFrame(first["sim/changes"])  # type: ignore[arg-type]
    csv = read_changes_csv(a / CHANGES_CSV)
    assert set(graph["id"]) == set(csv["id"]) == set(plan["id"])
    assert graph["injected"].tolist() == [True] * len(graph)
    assert csv["description"].str.startswith("Simulated: ").all()
    assert set(csv["injected"].astype(str)) == {"True"}
    sources = {
        "data_revision": ["sales_history"],
        "price_change": ["price_list"],
        "model_bump": ["model"],
    }
    assert all(s == sources[k] for s, k in zip(graph["sources"], graph["kind"], strict=True))
    bump = graph.loc[graph["kind"] == "model_bump"]
    assert bump["affects"].tolist() == [len(inp.skus)]  # model_bump AFFECTS every forecast SKU
    assert (graph.loc[graph["kind"] != "model_bump", "affects"] == 1).all()
    per_cycle = graph.loc[graph["kind"] != "model_bump"].groupby(["cycle", "kind"]).size()
    sim = cfg.simulation
    want = {
        "data_revision": sim.data_revisions_per_cycle,
        "price_change": sim.price_changes_per_cycle,
    }
    assert all(n == want[k] for (_, k), n in per_cycle.items())
    assert len(per_cycle) == 2 * len(results)

    people = pd.DataFrame(first["sim/planners"])  # type: ignore[arg-type]
    assert len(people) == 4 and people["persona"].str.startswith("simulated").all()
    ovr = pd.DataFrame(first["sim/overrides"])  # type: ignore[arg-type]
    csv_ovr = pd.read_csv(a / OVERRIDES_CSV)
    assert set(ovr["id"]) == set(csv_ovr["id"]) and len(ovr) == len(csv_ovr) > 0
    assert ovr["simulated"].tolist() == [True] * len(ovr)
    assert ovr["reason"].str.startswith("Simulated:").all()
    assert (ovr["planners"].str.len() == 1).all() and (ovr["forecasts"].str.len() == 1).all()
    assert (csv_ovr.groupby(["cycle", "planner"]).size() <= sim.overrides_per_planner).all()
    assert (csv_ovr["id"] == "ovr:" + csv_ovr["planner"] + ":" + csv_ovr["forecast_id"]).all()


def test_leakage_with_changes_applied(
    forecast_inputs: ForecastInputs, forecast_store: StoreFactory
) -> None:
    """WP3 leakage test with the WP4 plan applied: perturbing data after as_of (frames, graph
    SOLD, and therefore the plan's eligibility checks) leaves the cycle's features and forecasts
    unchanged; the plan itself does change the cycle's inputs (not vacuous)."""
    inp = forecast_inputs
    cfg = _sim_cfg(inp)
    cycles = planning_cycles(cfg.cycles, cfg.model)
    cycle = cycles[0]
    ids = [c.id for c in cycles]
    plan = plan_changes(inp.skus, ids, cfg.simulation, sales=inp.sales)
    clean = forecast_store(None)
    base = cycle_features(clean, cycle, inp.sales, inp.prices, skus=inp.skus, cfg=cfg, changes=plan)
    base_fc = forecast(base, cfg.model)

    def perturb(df: pd.DataFrame, col: str) -> pd.DataFrame:
        late = df["week_start"] > pd.Timestamp(cycle.as_of)
        out = df.copy()
        out.loc[late, col] = out.loc[late, col] * 7 + 3
        return out

    ws = perturb(perturb(inp.frames.weekly_sales, "qty"), "price")
    dirty = forecast_store(replace(inp.frames, weekly_sales=ws))
    sales, prices = perturb(inp.sales, "qty"), perturb(inp.prices, "price")
    plan2 = plan_changes(inp.skus, ids, cfg.simulation, sales=sales)
    assert_frame_equal(plan2.loc[plan2["cycle"] == cycle.id], plan.loc[plan["cycle"] == cycle.id])
    feats = cycle_features(dirty, cycle, sales, prices, skus=inp.skus, cfg=cfg, changes=plan2)
    assert_frame_equal(feats.train, base.train)
    assert_frame_equal(feats.predict, base.predict)
    assert_frame_equal(forecast(feats, cfg.model).predict, base_fc.predict)

    raw = cycle_features(clean, cycle, inp.sales, inp.prices, skus=inp.skus, cfg=cfg)
    assert not raw.predict.equals(base.predict)  # the cycle's own changes reach its features
    hit = set(plan.loc[(plan["cycle"] == cycle.id) & (plan["kind"] != "model_bump"), "sku"])
    diff = raw.predict.compare(base.predict, keep_shape=True).notna().any(axis=1)
    assert set(base.predict.loc[diff, "sku"]) <= hit  # only the changed SKUs' rows move


# ---------------------------------------------------------------- built store


def test_built_store_simulation(built_store: relate.Connection) -> None:
    """On the real store (after `ft build --step simulation`): changes in graph == changes.csv,
    counts per cycle match settings, everything labeled simulated."""
    if not run_query(built_store, "sim/changes"):
        pytest.skip("no simulation in the built store (run `ft build --step simulation`)")
    if not (CFG.paths.ground_truth_dir / CHANGES_CSV).is_file():
        pytest.skip("no data/ground_truth/changes.csv")
    check = check_simulation(built_store, CFG.paths.ground_truth_dir)
    assert check.ok, check
    graph = pd.DataFrame(run_query(built_store, "sim/changes"))
    kinds = graph.groupby("kind").size().to_dict()
    assert kinds == {
        "data_revision": SIM.data_revisions_per_cycle * CFG.cycles.count,
        "price_change": SIM.price_changes_per_cycle * CFG.cycles.count,
        "model_bump": 1,
    }
    assert graph.loc[graph["kind"] == "model_bump", "cycle"].tolist() == [
        CYCLES[SIM.model_bump_cycle - 1]
    ]
    summary = pd.DataFrame(run_query(built_store, "forecast/cycle_summary"))
    bumped = summary["cycle"].map(week_monday) >= date.fromisoformat(
        str(week_monday(CYCLES[SIM.model_bump_cycle - 1]))
    )
    assert summary.loc[bumped, "model_version"].nunique() == 1
    assert set(summary.loc[bumped, "model_version"]).isdisjoint(
        summary.loc[~bumped, "model_version"]
    )


# ---------------------------------------------------------------- overrides stay out of the model


def test_overrides_never_enter_features_or_training(
    forecast_inputs: ForecastInputs, forecast_store: StoreFactory, tmp_path: Path
) -> None:
    """Overrides only adjust the final value used in FVA and explanations: cycles rerun on a
    store holding overrides give the same features and forecasts as without them, and no
    feature/training code path or forecast query reads Override or ADJUSTS."""
    inp = forecast_inputs
    cfg = _sim_cfg(inp)
    conn = forecast_store(None)
    stats = RetryStats()
    plan, results = run_cycles(conn, cfg, inp.sales, inp.prices, inp.skus, stats)
    before = pd.DataFrame(run_query(conn, "forecast/additivity")).sort_values(
        "id", ignore_index=True
    )
    last = results[-1].cycle
    feats_before = cycle_features(
        conn, last, inp.sales, inp.prices, skus=inp.skus, cfg=cfg, changes=plan
    )

    sim = run_simulation(conn, inp.sales, inp.prices, inp.skus, cfg, tmp_path, stats)
    assert len(sim.overrides) > 0
    feats_after = cycle_features(
        conn, last, inp.sales, inp.prices, skus=inp.skus, cfg=cfg, changes=plan
    )
    assert_frame_equal(feats_after.train, feats_before.train)
    assert_frame_equal(feats_after.predict, feats_before.predict)
    run_cycles(conn, cfg, inp.sales, inp.prices, inp.skus, stats)
    after = pd.DataFrame(run_query(conn, "forecast/additivity")).sort_values(
        "id", ignore_index=True
    )
    assert_frame_equal(after, before)  # identical forecasts with overrides in the store
    assert len(run_query(conn, "sim/overrides")) == len(sim.overrides)  # cycles keep overrides

    root = Path(__file__).resolve().parents[1]
    model_paths = [
        *sorted((root / "src/forecasttrail/forecast").glob("*.py")),
        *sorted((root / "queries/features").glob("*.cypher")),
        *sorted((root / "queries/forecast").glob("*.cypher")),
        *(
            root / "queries/load" / f"{q}.cypher"
            for q in ("cycles", "forecasts", "driven_by", "revises")
        ),
    ]
    for path in model_paths:
        text = path.read_text()
        assert "Override" not in text and "ADJUSTS" not in text, path


# ---------------------------------------------------------------- goldens (built store)

GOLDEN_DIR = CFG.paths.queries_dir / "golden"


def _approx(rows: list[dict]) -> list[dict]:
    return [
        {k: (pytest.approx(v, rel=1e-9) if isinstance(v, float) else v) for k, v in r.items()}
        for r in rows
    ]


@pytest.mark.parametrize("name", sorted(p.stem for p in GOLDEN_DIR.glob("sim_*.json")))
def test_built_store_sim_goldens(built_store: relate.Connection, name: str) -> None:
    """queries/golden/sim_*.json: {query, params, limit, total, rows}: the first `limit` rows of
    the query on the built track-A store (after `ft build --step simulation`)."""
    golden = json.loads((GOLDEN_DIR / f"{name}.json").read_text())
    if not run_query(built_store, "sim/planners"):
        pytest.skip("no simulation in the built store (run `ft build --step simulation`)")
    rows = run_query(built_store, golden["query"], golden["params"])
    assert len(rows) == golden["total"]
    assert rows[: golden["limit"]] == _approx(golden["rows"])
