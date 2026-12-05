"""WP3: planning cycles, LightGBM tweedie, split-conformal p10/p90, SHAP top-k + OTHER.

Acceptance (design doc): 12 cycles written; for every forecast base + sum(SHAP) equals the
prediction within 1e-6; leakage test passes. Plan: L-d (forecast-set cutoff), determinism.
The model tests run on the WP2 real-data fixture slice (tests/fixtures/plugin_track_a.py).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
import relate
from pandas.testing import assert_frame_equal

from forecasttrail.config import get_config
from forecasttrail.forecast.calendar import (
    Cycle,
    iso_week,
    model_version,
    planning_cycles,
    week_monday,
    week_plus,
)
from forecasttrail.forecast.cycles import (
    _write_drivers,
    check_graph,
    cycle_features,
    run_cycle,
    theme_momentum,
    write_lineage,
)
from forecasttrail.forecast.features import OTHER, driver_sources, feature_names
from forecasttrail.forecast.model import forecast, top_drivers
from forecasttrail.graph import RetryStats, run_query
from forecasttrail.graph.build import BaseFrames
from forecasttrail.graph.checks import non_date_temporals
from forecasttrail.ingest.clean import iso_week_monday
from forecasttrail.ingest.pipeline import build_tables
from forecasttrail.sim import apply_changes, no_changes
from tests.fixtures.plugin_track_a import ForecastInputs
from tests.test_ingest import raw_rows, row

StoreFactory = Callable[[BaseFrames | None], relate.Connection]
CFG = get_config()


# ---------------------------------------------------------------- calendar


def test_twelve_cycles_from_settings() -> None:
    cycles = planning_cycles(CFG.cycles, CFG.model)
    assert len(cycles) == CFG.cycles.count == 12
    assert [c.id for c in cycles] == [f"2011-W{n}" for n in range(30, 42)]
    for c in cycles:
        assert c.as_of.weekday() == 6  # Sunday
        assert c.as_of + timedelta(days=1) == week_monday(c.id)
        assert c.model_version == model_version(CFG.model)
    assert week_plus("2009-W52", 1) == "2009-W53"  # 2009 has 53 ISO weeks
    assert iso_week(date(2011, 8, 1)) == "2011-W31"


def test_driver_lineage() -> None:
    sources = driver_sources(CFG.model)
    assert set(sources) == {*feature_names(CFG.model), OTHER}
    assert sources[OTHER] == []  # OTHER has no lineage (plan §3, ADR-0007)
    assert sources["theme_momentum"] == ["product_graph", "sales_history"]
    assert sources["horizon"] == ["model"]
    valid = {"sales_history", "price_list", "product_graph", "calendar", "model"}
    assert all(set(s) <= valid for s in sources.values())


# ---------------------------------------------------------------- L-d


def test_ld_build_tables_forecast_set_uses_pre_cycle_cutoff() -> None:
    """L-d: build_tables passes the Monday of cycles.first to the forecast-set selection."""
    cutoff = iso_week_monday(CFG.cycles.first)
    before = [(cutoff - timedelta(weeks=n)).strftime("%Y-%m-%d 10:00") for n in (3, 2, 1)]
    after = [(cutoff + timedelta(weeks=n)).strftime("%Y-%m-%d 10:00") for n in (0, 1, 2)]
    rows = []
    for i, d in enumerate(before):
        rows.append(row(invoice=f"5{i}0", sku="11111", desc="STEADY", qty=10, date=d))
        rows.append(row(invoice=f"5{i}1", sku="22222", desc="BOOM", qty=8, date=d))
    rows.append(row(invoice="560", sku="33333", desc="LATE", qty=1, date=before[-1]))
    for i, d in enumerate(after):  # after the cutoff: must not change the ranking or eligibility
        rows.append(row(invoice=f"6{i}1", sku="22222", desc="BOOM", qty=900, date=d))
        rows.append(row(invoice=f"6{i}2", sku="33333", desc="LATE", qty=900, date=d))
    scope = CFG.scope.model_copy(update={"forecast_top_n": 1, "forecast_min_weeks": 2})
    tables, stats = build_tables(raw_rows(*rows), CFG.model_copy(update={"scope": scope}))
    fset = tables["forecast_set"]
    assert fset["sku"].tolist() == ["11111"]  # BOOM would rank first, LATE would qualify
    assert fset["weeks_with_sales"].tolist() == [3]
    assert stats["forecast_set_before"] == cutoff.date().isoformat()


# ---------------------------------------------------------------- sim seam


def test_apply_changes_passes_empty_frame_through() -> None:
    sales = pd.DataFrame({"sku": ["a"], "week_start": [pd.Timestamp("2011-01-03")], "qty": [1]})
    prices = pd.DataFrame({"sku": ["a"], "week_start": [pd.Timestamp("2011-01-03")], "price": [2]})
    s, p = apply_changes(sales, prices, no_changes(), "2011-W30")
    assert s is sales and p is prices  # non-empty plans: tests/test_sim.py (WP4)


# ---------------------------------------------------------------- SHAP rows


def test_top_drivers_rank_and_other_sum() -> None:
    contrib = np.array([[0.1, -0.5, 0.3, 0.05, -0.2, 0.01, 0.02]])
    values = np.array([[1.0, np.nan, 3.0, 4.0, 5.0, 6.0, 7.0]])
    names = [f"f{i}" for i in range(7)]
    rows = top_drivers(contrib, values, names, 3)[0]
    assert [r["driver"] for r in rows] == ["f1", "f2", "f4", OTHER]
    assert [r["rank"] for r in rows] == [1, 2, 3, 4]
    assert rows[0]["feature_value"] is None  # NaN feature -> null
    assert rows[-1]["feature_value"] is None
    assert math.isclose(rows[-1]["shap"], 0.1 + 0.05 + 0.01 + 0.02)
    assert math.isclose(sum(r["shap"] for r in rows), contrib.sum())


# ---------------------------------------------------------------- model on the fixture slice


def _first_cycle(inputs: ForecastInputs) -> Cycle:
    return planning_cycles(inputs.cfg.cycles, inputs.cfg.model)[0]


def _perturb_after(df: pd.DataFrame, col: str, as_of: date) -> pd.DataFrame:
    late = df["week_start"] > pd.Timestamp(as_of)
    out = df.copy()
    out.loc[late, col] = out.loc[late, col] * 7 + 3
    return out


def test_features_respect_as_of(forecast_inputs: ForecastInputs, forecast_store: StoreFactory):
    conn = forecast_store(None)
    cycle = _first_cycle(forecast_inputs)
    feats = cycle_features(
        conn,
        cycle,
        forecast_inputs.sales,
        forecast_inputs.prices,
        skus=forecast_inputs.skus,
        cfg=forecast_inputs.cfg,
    )
    last = pd.Timestamp(cycle.last_week)
    assert (feats.train["origin"] < last).all()
    assert (feats.train["target"] <= last).all()  # every training target is known at as_of
    assert (feats.predict["origin"] == last).all()
    horizons = forecast_inputs.cfg.cycles.horizons
    assert len(feats.predict) == len(forecast_inputs.skus) * len(horizons)
    targets = {iso_week(t.date()) for t in feats.predict["target"]}
    assert targets == {week_plus(cycle.id, h) for h in horizons}  # target = cycle week + h


def test_leakage_perturbing_data_after_as_of_changes_nothing(
    forecast_inputs: ForecastInputs, forecast_store: StoreFactory
) -> None:
    """Perturb every sale and price after as_of (frames and graph SOLD): the cycle's features,
    graph feature, forecasts, quantiles and SHAP stay identical."""
    inp = forecast_inputs
    cycle = _first_cycle(inp)
    clean = forecast_store(None)
    base_feats = cycle_features(clean, cycle, inp.sales, inp.prices, skus=inp.skus, cfg=inp.cfg)
    base_fc = forecast(base_feats, inp.cfg.model)

    ws = _perturb_after(inp.frames.weekly_sales, "qty", cycle.as_of)
    ws = _perturb_after(ws, "price", cycle.as_of)
    perturbed = replace(inp.frames, weekly_sales=ws)
    dirty = forecast_store(perturbed)
    sales = _perturb_after(inp.sales, "qty", cycle.as_of)
    prices = _perturb_after(inp.prices, "price", cycle.as_of)
    feats = cycle_features(dirty, cycle, sales, prices, skus=inp.skus, cfg=inp.cfg)
    fc = forecast(feats, inp.cfg.model)

    assert_frame_equal(feats.train, base_feats.train)
    assert_frame_equal(feats.predict, base_feats.predict)
    assert_frame_equal(fc.predict, base_fc.predict)
    np.testing.assert_array_equal(fc.contrib, base_fc.contrib)
    assert fc.base_value == base_fc.base_value

    # not vacuous: the perturbation is visible to a later cycle and to the graph feature
    later = planning_cycles(inp.cfg.cycles, inp.cfg.model)[-1]
    weeks = inp.cfg.model.theme_momentum_weeks
    tm_clean = theme_momentum(clean, inp.skus, [later.last_week], weeks)
    tm_dirty = theme_momentum(dirty, inp.skus, [later.last_week], weeks)
    assert not tm_clean.equals(tm_dirty)
    later_feats = cycle_features(dirty, later, sales, prices, skus=inp.skus, cfg=inp.cfg)
    later_base = cycle_features(clean, later, inp.sales, inp.prices, skus=inp.skus, cfg=inp.cfg)
    assert not later_feats.predict.equals(later_base.predict)


def test_determinism_same_seed_same_forecasts(
    forecast_inputs: ForecastInputs, forecast_store: StoreFactory
) -> None:
    inp = forecast_inputs
    conn = forecast_store(None)
    cycle = _first_cycle(inp)
    feats = cycle_features(conn, cycle, inp.sales, inp.prices, skus=inp.skus, cfg=inp.cfg)
    a, b = forecast(feats, inp.cfg.model), forecast(feats, inp.cfg.model)
    assert_frame_equal(a.predict, b.predict)
    np.testing.assert_array_equal(a.contrib, b.contrib)
    assert a.base_value == b.base_value
    other_seed = inp.cfg.model.model_copy(update={"seed": inp.cfg.model.seed + 1})
    assert bool(forecast(feats, other_seed).predict["value"].notna().all())


def _graph_forecasts(conn: relate.Connection) -> pd.DataFrame:
    rows = run_query(conn, "forecast/additivity")
    return pd.DataFrame(rows).sort_values("id", ignore_index=True)


def _run_all(conn: relate.Connection, inp: ForecastInputs) -> list:
    stats = RetryStats()
    write_lineage(conn, inp.cfg, stats)
    previous: dict = {}
    results = []
    for cycle in planning_cycles(inp.cfg.cycles, inp.cfg.model):
        res = run_cycle(
            conn,
            cycle,
            inp.sales,
            inp.prices,
            skus=inp.skus,
            cfg=inp.cfg,
            previous=previous,
            stats=stats,
            cache={},
        )
        previous = res.previous
        results.append(res)
    return results


def test_written_cycles_additivity_and_contract(
    forecast_inputs: ForecastInputs, forecast_store: StoreFactory
) -> None:
    """Every written forecast: Cycle.base_value + sum(DRIVEN_BY.shap incl. OTHER) = log(value)
    within 1e-6; exactly one IN_CYCLE; top-k + OTHER edges; REVISES to the previous cycle."""
    inp = forecast_inputs
    conn = forecast_store(None)
    results = _run_all(conn, inp)
    k = inp.cfg.model.shap_top_k
    n_h = len(inp.cfg.cycles.horizons)
    n = len(inp.skus) * n_h * len(results)

    check = check_graph(conn, k)
    assert check.ok(n)
    assert check.forecasts == n
    assert check.max_additivity_error <= 1e-6
    graph = _graph_forecasts(conn)
    assert len(graph) == n
    err = (graph["base_value"] + graph["shap_sum"] - np.log(graph["value"])).abs()
    assert err.max() <= 1e-6
    assert (graph["n_drivers"] == k + 1).all()

    summary = check.summary
    assert summary["cycle"].tolist() == [r.cycle.id for r in results]
    assert summary["forecasts"].tolist() == [len(inp.skus) * n_h] * len(results)
    # REVISES: horizons 1..n_h-1 of a cycle revise the previous cycle's forecast
    assert summary["revises"].tolist() == [0] + [len(inp.skus) * (n_h - 1)] * (len(results) - 1)
    deltas = run_query(
        conn,
        "explain/history",
        {"sku": inp.skus[0], "week": week_plus(results[-1].cycle.id, 1)},
    )
    assert len(deltas) == min(len(results), n_h)

    other = conn.execute(
        "MATCH (:Forecast)-[x:DRIVEN_BY]->(:Driver {name: 'OTHER'}) "
        "RETURN count(x) AS n, max(x.rank) AS r, count(x.feature_value) AS fv"
    ).data()
    assert dict(other[0]) == {"n": n, "r": k + 1, "fv": 0}
    bounds = conn.execute(
        "MATCH (f:Forecast) WHERE NOT (f.p10 <= f.value AND f.value <= f.p90 AND f.p10 >= 0) "
        "RETURN count(f) AS n"
    ).data()
    assert dict(bounds[0]) == {"n": 0}
    assert non_date_temporals(conn) == []  # Cycle.as_of is a DATE


def test_rerun_is_idempotent(forecast_inputs: ForecastInputs, forecast_store: StoreFactory):
    """Same seed, run twice on the same store: identical forecasts, no duplicate nodes/edges."""
    inp = forecast_inputs
    conn = forecast_store(None)
    _run_all(conn, inp)
    first = _graph_forecasts(conn)
    rels = run_query(conn, "meta/rel_counts")
    _run_all(conn, inp)
    assert_frame_equal(_graph_forecasts(conn), first)
    assert run_query(conn, "meta/rel_counts") == rels


def test_built_store_cycles_additivity(built_store: relate.Connection) -> None:
    """On the real store (when `ft build --step cycles` has run): 12 cycles, 300 SKUs x 4
    horizons each, additivity within 1e-6 for every forecast, one IN_CYCLE each."""
    check = check_graph(built_store, CFG.model.shap_top_k)
    if check.forecasts == 0:
        pytest.skip("no cycles in the built store (run `ft build --step cycles`)")
    n = CFG.cycles.count * CFG.scope.forecast_top_n * len(CFG.cycles.horizons)
    assert check.ok(n)
    assert len(check.summary) == CFG.cycles.count


def test_write_drivers_replaces_the_edge_set(
    forecast_inputs: ForecastInputs, forecast_store: StoreFactory
) -> None:
    """_write_drivers twice with different driver sets: the driver that left is gone, the new
    one is there, values are the second call's, no duplicate edges (WP4 stale-edge clear)."""
    inp = forecast_inputs
    conn = forecast_store(None)
    stats = RetryStats()
    write_lineage(conn, inp.cfg, stats)
    res = run_cycle(conn, _first_cycle(inp), inp.sales, inp.prices, skus=inp.skus, cfg=inp.cfg)
    fid, other = res.forecasts[0]["id"], res.forecasts[1]["id"]

    def group(drivers: list[str], shap: float) -> list[dict]:
        return [
            {"id": fid, "driver": d, "shap": shap, "rank": r, "feature_value": None}
            for r, d in enumerate(drivers, start=1)
        ]

    def edges(forecast_id: str) -> list[tuple[str, float]]:
        rows = conn.execute(
            "MATCH (:Forecast {id: $id})-[x:DRIVEN_BY]->(d:Driver) "
            "RETURN d.name AS d, x.shap AS s ORDER BY d",
            {"id": forecast_id},
        ).data()
        return [(r["d"], r["s"]) for r in rows]

    untouched = edges(other)
    _write_drivers(conn, [group(["lag_1", "lag_2", OTHER], 0.1)], 5000, stats)
    assert edges(fid) == [(OTHER, 0.1), ("lag_1", 0.1), ("lag_2", 0.1)]
    _write_drivers(conn, [group(["lag_1", "price", OTHER], 0.2)], 5000, stats)
    assert edges(fid) == [(OTHER, 0.2), ("lag_1", 0.2), ("price", 0.2)]  # lag_2 gone, no dups
    assert edges(other) == untouched  # other forecasts keep their edges
