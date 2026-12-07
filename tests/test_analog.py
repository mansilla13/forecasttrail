"""WP6: analog queries, leakage rules L-a / L-b, curve construction, tuning isolation, E4 table,
cold-start Forecast writes (plan §3 contract)."""

from __future__ import annotations

import dataclasses
import json
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest
import relate

from forecasttrail.analog.method import (
    AnalogParams,
    GraphReader,
    Launch,
    Tuned,
    as_date,
    bootstrap_table,
    cold_start_curve,
    cosine_weight,
    curve_arrays,
    evaluate,
    fetch_pool,
    find_analogs,
    forecast_rows,
    iso_week_id,
    iso_week_plus,
    rank,
    read_launches,
    tune,
)
from forecasttrail.analog.step import write_cold_start
from forecasttrail.config import get_config
from forecasttrail.graph import RetryStats, run_query
from tests.fixtures.plugin_track_b import (
    LEAK_BOUGHT,
    LEAK_EXPECTED,
    LEAK_LAUNCH,
    LEAK_NEW,
    LEAK_PRODUCTS,
    LEAK_WEEK,
    ORTHO_LAUNCH,
)
from tests.goldens_track_b import (
    COLD_START_COUNTS,
    cold_start_counts,
    compute_goldens,
    golden_path,
)

ACFG = get_config().analog
SMALL = ACFG.model_copy(
    update={
        "grid_w_theme": [0.0, 0.1],
        "grid_w_price": [0.0, 0.2],
        "grid_k": [3, 5],
        "grid_mix": [0.0, 0.5, 1.0],
        "grid_shrink": [0.5, 1.0],
        "bootstrap_resamples": 200,
    }
)
PARAMS = AnalogParams(w_theme=0.05, w_price=0.1, k=3, mix=0.5, k_week1=3, k_vector=3)


def _tuned(weeks: int = 8) -> Tuned:
    return Tuned(PARAMS, 1, {"day0": np.ones((2, weeks)), "week1": np.ones((2, weeks))},
                 pd.DataFrame())  # fmt: skip


# ---------------------------------------------------------------- L-b: curve_complete <= launch


def test_lb_day0_excludes_candidate_completing_one_day_after_launch(
    leak_graph: relate.Connection, leak_launch: Launch
) -> None:
    rows = find_analogs(GraphReader(leak_graph), leak_launch, "day0", 50)
    got = set(rows["sku"])
    assert "L1" not in got  # curve_complete = launch + 1 day
    assert {"A1", "E1"} <= got  # launch - 1 day, and exactly launch (boundary is eligible)
    assert LEAK_NEW not in got
    late_cc = LEAK_PRODUCTS["L1"][2] + timedelta(weeks=8)
    assert late_cc == LEAK_LAUNCH + timedelta(days=1)


def test_lb_week1_excludes_candidate_completing_one_day_after_launch(
    leak_graph: relate.Connection, leak_launch: Launch
) -> None:
    rows = find_analogs(GraphReader(leak_graph), leak_launch, "week1", 50)
    assert "L1" not in set(rows["sku"])  # c1 bought L1 before launch: only L-b removes it
    pool = fetch_pool(GraphReader(leak_graph), leak_launch, ACFG)
    assert "L1" not in set(pool.skus)


def test_launch_param_is_a_date(leak_launch: Launch) -> None:
    assert type(leak_launch.launch).__name__ == "date"
    assert leak_launch.launch_week == LEAK_WEEK == "2011-W09"


# ---------------------------------------------------------------- L-a: first_week < launch week


def test_la_late_customers_change_neither_shared_nor_p_customers(
    leak_graph: relate.Connection, leak_launch: Launch
) -> None:
    rows = find_analogs(GraphReader(leak_graph), leak_launch, "week1", 50).set_index("sku")
    got = {s: (int(r["shared_customers"]), int(r["p_customers"])) for s, r in rows.iterrows()}
    assert got == LEAK_EXPECTED
    # the fixture really has late customers that would change both counts without L-a
    all_a1 = {c for c, s, _ in LEAK_BOUGHT if s == "A1"}
    early_n1 = {c for c, s, w in LEAK_BOUGHT if s == "N1" and w <= LEAK_WEEK}
    assert len(all_a1) == 5 != LEAK_EXPECTED["A1"][1]
    assert len(all_a1 & early_n1) == 2 != LEAK_EXPECTED["A1"][0]
    a1 = rows.loc["A1"]
    assert a1["overlap"] == pytest.approx(1 / 3)
    assert a1["cosine"] == pytest.approx(1 / np.sqrt(3 * 2))  # n_early = c1, c2


def test_week1_launch_week_is_an_iso_string(
    leak_graph: relate.Connection, leak_launch: Launch
) -> None:
    reader = GraphReader(leak_graph)
    rows = find_analogs(reader, leak_launch, "week1", 50)
    name, params = reader.log[-1]
    assert name == "analog/week1" and params["launch_week"] == "2011-W09"
    assert {"sku", "description", "shared_customers", "p_customers", "overlap", "cosine"} <= set(
        rows.columns
    )
    assert rows.set_index("sku").loc["A1", "description"] == "RED HEART CUP"
    # an int week (the old params_base dummy) silently matches nothing: refuse it up front
    with pytest.raises(ValueError, match="ISO week id"):
        find_analogs(reader, _IntWeek(leak_launch), "week1", 50)


class _IntWeek(Launch):
    """A Launch whose launch_week is an int (to prove find_analogs refuses it)."""

    def __init__(self, base: Launch) -> None:
        super().__init__(base.sku, base.launch, base.split)

    @property
    def launch_week(self) -> str:  # type: ignore[override]
        return 70  # type: ignore[return-value]


def test_iso_week_ids_compare_chronologically() -> None:
    assert iso_week_plus("2010-W52", 1) == "2011-W01"
    assert iso_week_id(LEAK_LAUNCH) == "2011-W09"
    ids = ["2011-W10", "2010-W45", "2011-W09", "2010-W52", "2011-W01"]
    assert sorted(ids) == ["2010-W45", "2010-W52", "2011-W01", "2011-W09", "2011-W10"]


# ---------------------------------------------------------------- score scale (1 + cos) / 2


def test_orthogonal_analog_weighs_zero_identical_weighs_one(ortho_graph: relate.Connection) -> None:
    lc = Launch("O0", ORTHO_LAUNCH, "test")
    reader = GraphReader(ortho_graph)
    raw = find_analogs(reader, lc, "day0", 10).set_index("sku")
    assert raw.loc["SAME", "sim"] == pytest.approx(1.0)
    assert raw.loc["OTHER", "sim"] == pytest.approx(0.5)  # Relate scale: orthogonal = 0.5
    pool = fetch_pool(reader, lc, ACFG)
    for method in ("day0", "vector"):
        p = dataclasses.replace(PARAMS, w_theme=0.0, w_price=0.0, k=2, k_vector=2)
        idx, w = rank(pool, p, method)  # type: ignore[arg-type]
        weights = dict(zip(pool.skus[idx], w, strict=True))
        assert weights == {"SAME": pytest.approx(1.0), "OTHER": pytest.approx(0.0)}
    assert cosine_weight(np.array([0.5, 1.0, 0.2])).tolist() == [0.0, 1.0, 0.0]


# ---------------------------------------------------------------- curves


def test_curve_arrays_weeks_since_launch_week() -> None:
    df = pd.DataFrame(
        {
            "sku": ["A", "A", "A"],
            "first_sale": [pd.Timestamp("2011-03-02")] * 3,  # Wednesday
            "week_start": pd.to_datetime(["2011-02-28", "2011-03-07", "2011-04-25"]),
            "qty": [4, 6, 9],  # week 1, week 2, week 9 (dropped)
        }
    )
    got = curve_arrays(df, ["A", "B"], 8)
    assert got["A"].tolist() == [4, 6, 0, 0, 0, 0, 0, 0]
    assert got["B"].sum() == 0


def test_cold_start_curve_shape_and_level() -> None:
    shapes = np.array([[0.5, 0.5, 0.0], [0.0, 0.5, 0.5]])
    levels = np.array([10.0, 30.0])
    w = np.array([0.75, 0.25])
    day0 = cold_start_curve(shapes, levels, w)
    assert day0.sum() == pytest.approx(0.75 * 10 + 0.25 * 30)  # weighted mean level
    assert (day0 / day0.sum()).tolist() == pytest.approx([0.375, 0.5, 0.125])
    week1 = cold_start_curve(shapes, levels, w, week1_obs=6.0)
    assert week1[0] == pytest.approx(6.0)  # matches the observed week 1
    assert week1 / week1.sum() == pytest.approx(day0 / day0.sum())  # same shape
    assert cold_start_curve(np.zeros((0, 3)), np.zeros(0), np.zeros(0)).tolist() == [0, 0, 0]
    keep = cold_start_curve(shapes, levels, w, week1_obs=6.0, shrink=0.0)
    assert keep == pytest.approx(day0)  # shrink 0 keeps the day-0 level
    half = cold_start_curve(shapes, levels, w, week1_obs=6.0, shrink=0.5).sum()
    assert half == pytest.approx(np.expm1(0.5 * np.log1p(day0.sum()) + 0.5 * np.log1p(16.0)))


def test_pool_shapes_sum_to_one_and_candidates_precede_launch(
    analog_slice: tuple[relate.Connection, list[Launch]],
) -> None:
    conn, launches = analog_slice
    reader = GraphReader(conn)
    for lc in launches:
        pool = fetch_pool(reader, lc, ACFG)
        assert np.allclose(pool.shapes.sum(axis=1), 1.0)
        assert (pool.levels > 0).all()
        if len(pool.skus) == 0:
            continue
        meta = reader.df("analog/products", {"skus": list(pool.skus)})
        assert (meta["curve_complete"] <= lc.launch).all()  # L-b
        assert (meta["first_sale"] < lc.launch).all()  # design doc leakage check


def test_python_rerank_matches_day0_query(
    analog_slice: tuple[relate.Connection, list[Launch]],
) -> None:
    conn, launches = analog_slice
    reader = GraphReader(conn)
    p = dataclasses.replace(PARAMS, w_theme=0.1, w_price=0.2, k=5)
    for lc in launches[:8]:
        pool = fetch_pool(reader, lc, ACFG)
        idx, w = rank(pool, p, "day0")
        q = find_analogs(reader, lc, "day0", 5, w_theme=0.1, w_price=0.2)
        q = q[q["sku"].isin(list(pool.skus))]  # rows with a curve
        assert list(pool.skus[idx]) == q["sku"].tolist()[: len(idx)]
        assert w.sum() == pytest.approx(1.0) if len(idx) else True


# ---------------------------------------------------------------- week-1 rescaling reads week 1 only


def test_forecasts_ignore_new_product_weeks_after_week1(
    analog_slice: tuple[relate.Connection, list[Launch]],
) -> None:
    conn, launches = analog_slice
    test = [lc for lc in launches if lc.split == "test"][:5]
    for lc in test:  # one launch at a time: an earlier test launch may be a later one's analog
        reader = GraphReader(conn)
        base = evaluate(reader, [lc], _tuned(), ACFG)
        reader._curves[lc.sku][1:] = reader._curves[lc.sku][1:] * 7.0 + 5.0
        again = evaluate(reader, [lc], _tuned(), ACFG)
        assert np.allclose(base["forecast"], again["forecast"])
        assert not np.allclose(base["actual"], again["actual"])


# ---------------------------------------------------------------- tuning isolation


def test_purge_gap_validation_curves_end_before_test_launches() -> None:
    """Every validation launch's curve (launch + curve_weeks weeks) ends before test_launch_from,
    so tuning and the p10/p90 multipliers never see an outcome dated inside the test window."""
    cfg = get_config()
    gap = timedelta(weeks=cfg.analog.curve_weeks)
    test_from = as_date(cfg.scope.test_launch_from)
    assert as_date(cfg.scope.validation_launch_to) + gap < test_from
    validation = read_launches(cfg.paths.processed_dir, "validation")
    assert validation, "no validation launches in the processed launch set"
    assert max(lc.launch for lc in validation) + gap < test_from


def test_tuning_reads_only_validation_launches(
    analog_slice: tuple[relate.Connection, list[Launch]],
) -> None:
    conn, launches = analog_slice
    validation = [lc for lc in launches if lc.split == "validation"]
    test_skus = {lc.sku for lc in launches if lc.split == "test"}
    reader = GraphReader(conn)
    tuned = tune(reader, validation, SMALL)
    assert tuned.n_launches == len(validation)
    asked_new = {p["new"] for _, p in reader.log if "new" in p}
    assert asked_new == {lc.sku for lc in validation}
    assert not (reader.asked_skus() & test_skus)  # no test launch as $new or in $skus
    assert not (reader.returned_skus & test_skus)  # and none came back in any row
    assert tuned.params.k in SMALL.grid_k and tuned.params.mix in SMALL.grid_mix
    assert tuned.grid["selected"].sum() == 3  # one choice per stage


def test_tune_refuses_test_launches(
    analog_slice: tuple[relate.Connection, list[Launch]],
) -> None:
    conn, launches = analog_slice
    reader = GraphReader(conn)
    with pytest.raises(ValueError, match="validation launches only"):
        tune(reader, launches, SMALL)
    assert reader.log == []  # refused before reading anything


# ---------------------------------------------------------------- E4 table


def test_e4_table_columns_and_deterministic_ci(
    analog_slice: tuple[relate.Connection, list[Launch]],
) -> None:
    conn, launches = analog_slice
    test = [lc for lc in launches if lc.split == "test"]
    long = evaluate(GraphReader(conn), test, _tuned(), SMALL)
    t1, t2 = bootstrap_table(long, SMALL), bootstrap_table(long, SMALL)
    pd.testing.assert_frame_equal(t1, t2)
    assert set(zip(t1["mode"], t1["method"], strict=True)) == {
        (m, k) for m in ("day0", "week1") for k in ("analog", "theme_avg", "vector_knn")
    }
    assert (t1["n_launches"] == len(test)).all()
    for metric in ("wape", "total_err"):
        assert (t1[f"{metric}_lo"] <= t1[metric] + 1e-12).all()
        assert (t1[metric] <= t1[f"{metric}_hi"] + 1e-12).all()
    diffs = t1.loc[t1["method"] != "analog", "wape_minus_analog"].to_numpy(dtype=float)
    assert np.isfinite(diffs).all()
    # week-1 mode: every method's week 1 equals the observed week 1 (rescaling)
    w1 = long[(long["mode"] == "week1") & (long["horizon"] == 1)]
    ok = w1["forecast"] > 0
    assert np.allclose(w1.loc[ok, "forecast"], w1.loc[ok, "actual"])


# ---------------------------------------------------------------- cold-start Forecast writes


def test_cold_start_forecasts_follow_contract_and_are_idempotent(
    leak_graph: relate.Connection, leak_launch: Launch
) -> None:
    reader = GraphReader(leak_graph)
    forecasts, based_on = forecast_rows(reader, [leak_launch], _tuned(), ACFG)
    assert len(forecasts) == ACFG.curve_weeks
    assert forecasts[0]["id"] == f"{LEAK_NEW}:2011-W09:2011-W09"
    assert forecasts[-1]["horizon"] == 8 and forecasts[-1]["target_week"] == "2011-W16"
    assert {b["method"] for b in based_on} == {"day0"}
    assert {b["analog"] for b in based_on} <= {"A1", "E1"}  # never L1 (L-b) or itself
    for _ in range(2):  # second write must not duplicate anything
        n_f, n_b = write_cold_start(leak_graph, forecasts, based_on, batch_size=3,
                                    stats=RetryStats())  # fmt: skip
        counts = run_query(leak_graph, "analog/cold_start_counts")[0]
        assert counts == {"forecasts": n_f, "based_on": n_b, "in_cycle": 0, "bad_identity": 0}
    f = leak_graph.execute(
        "MATCH (f:Forecast {id: $id}) RETURN f.kind AS kind, f.cycle AS cycle, f.value AS v, "
        "f.p10 AS p10, f.p90 AS p90",
        {"id": forecasts[0]["id"]},
    ).data()[0]
    assert f["kind"] == "cold_start" and f["cycle"] == "2011-W09"
    assert f["p10"] <= f["v"] <= f["p90"]


def test_forecast_rows_refuse_week1_mode(
    leak_graph: relate.Connection, leak_launch: Launch
) -> None:
    with pytest.raises(ValueError, match="day-0"):
        forecast_rows(GraphReader(leak_graph), [leak_launch], _tuned(), ACFG, mode="week1")


# ---------------------------------------------------------------- goldens on the real store


def _approx_equal(got: object, want: object) -> None:
    """Recursive equality with floats at 1e-6 (goldens are rounded to 6 decimals)."""
    if isinstance(want, dict):
        assert isinstance(got, dict) and set(got) == set(want)
        for key in want:
            _approx_equal(got[key], want[key])
    elif isinstance(want, list):
        assert isinstance(got, list) and len(got) == len(want)
        for a, b in zip(got, want, strict=True):
            _approx_equal(a, b)
    elif isinstance(want, float):
        assert got == pytest.approx(want, abs=1e-6)
    else:
        assert got == want


@pytest.fixture(scope="module")
def built_goldens(built_store: relate.Connection) -> dict[str, dict[str, object]]:
    return compute_goldens(built_store)


@pytest.mark.parametrize("name", ["analog_22957", "analog_curves_22957", "analog_eligible_22957"])
def test_built_store_analog_goldens(built_goldens: dict[str, dict[str, object]], name: str) -> None:
    """analog/day0, week1 (launch 22957), curves + products (22957 and 2 analogs), eligible
    (row count + sha256 of sorted skus) match queries/golden/<name>.json."""
    want = json.loads(golden_path(name).read_text(encoding="utf-8"))
    _approx_equal(built_goldens[name], want)


def test_built_store_cold_start_counts_golden(built_store: relate.Connection) -> None:
    got = cold_start_counts(built_store)
    if not got.get("forecasts"):
        pytest.skip("the analogs build step has not run on this store")
    want = json.loads(golden_path(COLD_START_COUNTS).read_text(encoding="utf-8"))
    assert got == want == {"forecasts": 3928, "based_on": 19640, "in_cycle": 0, "bad_identity": 0}


def test_golden_files_end_with_a_newline() -> None:
    for path in sorted(golden_path("x").parent.glob("analog_*.json")):
        assert path.read_bytes().endswith(b"\n"), path


def test_day0_search_limit_matches_config() -> None:
    from forecasttrail.config import DAY0_SEARCH_LIMIT  # noqa: PLC0415

    text = (get_config().paths.queries_dir / "analog" / "day0.cypher").read_text(encoding="utf-8")
    assert f"LIMIT {DAY0_SEARCH_LIMIT}) SCORE AS sim" in text
    assert max(ACFG.k, *ACFG.grid_k) <= ACFG.day0_pool <= DAY0_SEARCH_LIMIT
    with pytest.raises(ValueError, match="SEARCH LIMIT"):
        ACFG.model_validate({**ACFG.model_dump(), "day0_pool": DAY0_SEARCH_LIMIT + 1})
