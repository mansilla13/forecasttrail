"""WP5.3 (ADR-0022): week-level change lineage.

- Relate date arithmetic the derived read windows depend on (phase B spike, pinned);
- `features.driver_reads` and the exactness gate G1 (a perturbed input week changes exactly the
  prediction-row features of the drivers whose reads contain it);
- `sim.lineage.change_alters` (the diff; decoys; no-op changes get no edge);
- `explain/change_lineage` on the fixture graph and the leakage rules (no features/forecast query
  reads ALTERS or read_*; an ALTERS edge after c2's last known week changes nothing);
- the ALTERS golden and gate G2 on the built store.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import relate

from forecasttrail.config import get_config
from forecasttrail.explain import change_items, explain_pair, explain_pair_lineage, lineage_rows
from forecasttrail.forecast.calendar import iso_week, planning_cycles, week_monday
from forecasttrail.forecast.cycles import driver_rows, split_weekly
from forecasttrail.forecast.features import (
    InputMatrices,
    driver_reads,
    driver_sources,
    input_matrices,
    matrix_features,
)
from forecasttrail.graph import open_store, run_query
from forecasttrail.ingest.pipeline import output_paths
from forecasttrail.sim import last_known_week, plan_changes
from forecasttrail.sim.lineage import change_alters
from forecasttrail.sim.step import CHANGES_CSV, read_changes_csv
from tests.fixtures.trail import load_fixture
from tests.goldens_lineage import CASES, compute, golden_path

CFG = get_config()
EPS = CFG.explain.lineage_epsilon
C1, C2 = "2011-W30", "2011-W31"
PRICE = "Simulated: list price of 85123A raised 10%"


# ---------------------------------------------------------------- Relate date arithmetic (spike)


def test_relate_date_minus_weeks_is_exact() -> None:
    """`date + duration({weeks: n})` (n from a parameter or an expression, negative too) is exact
    on relate-db 1.5.0 across a year boundary: the derived windows need nothing else."""
    conn = open_store()
    try:
        start = date(2010, 11, 1)
        rows = [{"iso": iso_week(start + timedelta(weeks=i)), "start": start + timedelta(weeks=i)}
                for i in range(20)]  # fmt: skip
        run_query(conn, "load/weeks", {"rows": rows})
        got = conn.execute(
            "MATCH (w:Week) UNWIND range(-60, 60) AS n "
            "RETURN w.start AS s, n, w.start + duration({weeks: n}) AS d, "
            "w.start - duration({weeks: n + 1}) AS e"
        ).data()
        assert len(got) == 20 * 121
        for r in got:
            assert r["d"] == r["s"] + timedelta(weeks=r["n"])
            assert r["e"] == r["s"] - timedelta(weeks=r["n"] + 1)
    finally:
        conn.close()


# ---------------------------------------------------------------- driver_reads


def test_driver_reads_match_adr_0022() -> None:
    m = CFG.model
    reads = driver_reads(m)
    want = {"lag_1": ("origin", 0, 0), "lag_2": ("origin", -1, -1), "lag_4": ("origin", -3, -3),
            "lag_52": ("target", -52, -52), "rolling_4": ("origin", -3, 0),
            "rolling_12": ("origin", -11, 0), "price": ("origin", 0, 0)}  # fmt: skip
    if m.lags == [1, 2, 4, 52] and m.rolling_windows == [4, 12] and m.season_length == 52:
        assert {k: (v.read_anchor, v.read_from, v.read_to) for k, v in reads.items()} == want
    assert set(reads) <= set(driver_sources(m))
    no_reads = {"week_of_year", "christmas_season", "horizon", "OTHER", "sku_age",
                "theme_momentum"}  # fmt: skip
    assert not (no_reads & set(reads))
    # lag_52 reads L-50 .. L-47 for horizons 1-4 (target - 52, target = L + h + 1)
    assert [o for h in (1, 4) for o in range(-60, 1) if reads["lag_52"].contains(o, h)] == [
        -50,
        -47,
    ]
    rows = {r["name"]: r for r in driver_rows(CFG)}
    assert rows["price"]["read_anchor"] == "origin" and rows["OTHER"]["read_from"] is None


# ---------------------------------------------------------------- G1: exactness


@pytest.fixture(scope="module")
def weekly() -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    paths = output_paths(CFG.paths.processed_dir)
    if not paths["weekly_sales"].is_file():
        pytest.skip("no processed data (run `ft data`)")
    sales, prices = split_weekly(pd.read_parquet(paths["weekly_sales"]))
    skus = sorted(pd.read_parquet(paths["forecast_set"])["sku"].astype(str).tolist())
    return sales, prices, skus


def _row(m: InputMatrices, i: int) -> InputMatrices:
    return InputMatrices([m.skus[i]], m.weeks, m.qty[i : i + 1].copy(),
                         m.price[i : i + 1].copy(), m.first[i : i + 1].copy())  # fmt: skip


def _changed(a: pd.DataFrame, b: pd.DataFrame, feats: list[str]) -> set[str]:
    out = set()
    for f in feats:
        x, y = a[f].to_numpy(dtype=float), b[f].to_numpy(dtype=float)
        if not np.array_equal(x, y, equal_nan=True):
            out.add(f)
    return out


def test_g1_exactness_of_read_windows(weekly) -> None:
    """Gate G1 (ADR-0022): for sampled SKUs and cycles, perturbing one week of L-60..L of qty or
    of price changes, at horizon h, exactly the prediction-row features of the drivers whose
    reads contain that week."""
    sales, prices, skus = weekly
    rng = np.random.default_rng(CFG.eval.e3a_sample_seed)
    cycles = planning_cycles(CFG.cycles, CFG.model)
    picks = [cycles[int(i)] for i in rng.choice(len(cycles), size=3, replace=False)]
    reads = driver_reads(CFG.model)
    horizons = list(CFG.cycles.horizons)
    checked = 0
    for cycle in picks:
        full = input_matrices(sales, prices, skus=skus, last_week=cycle.last_week)
        n_w = len(full.weeks)
        for i in rng.choice(len(skus), size=4, replace=False):
            base_m = _row(full, int(i))
            tm = np.full((1, n_w), np.nan)
            base = matrix_features(base_m, tm, model=CFG.model, horizons=horizons)
            feats = base.features
            for off in range(-60, 1):
                j = n_w - 1 + off
                for which in ("qty", "price"):
                    m = _row(full, int(i))
                    arr = m.qty if which == "qty" else m.price
                    if np.isnan(arr[0, j]):
                        continue
                    arr[0, j] += 1.0 if which == "qty" else 0.5
                    pert = matrix_features(m, tm, model=CFG.model, horizons=horizons)
                    for h in horizons:
                        a = base.predict.loc[base.predict["horizon"] == h]
                        b = pert.predict.loc[pert.predict["horizon"] == h]
                        want = {d for d, r in reads.items() if r.contains(off, h)
                                and (d == "price") == (which == "price")}  # fmt: skip
                        assert _changed(a, b, feats) == want, (cycle.id, skus[i], off, which, h)
                        checked += 1
    assert checked > 0


# ---------------------------------------------------------------- ALTERS diff


def _toy() -> tuple[pd.DataFrame, pd.DataFrame]:
    weeks = pd.date_range(week_monday("2011-W20"), week_monday("2011-W40"), freq="W-MON")
    rows = [{"sku": s, "week_start": w, "qty": q, "price": p}
            for s, q, p in (("A", 10, 2.0), ("B", 0, 3.0)) for w in weeks]  # fmt: skip
    return split_weekly(pd.DataFrame(rows))


def test_change_alters_diff_and_decoys() -> None:
    sales, prices = _toy()
    sales.loc[(sales["sku"] == "B") & (sales["week_start"] == week_monday("2011-W22")), "qty"] = 4
    changes = pd.DataFrame([
        {"id": "r", "cycle": "2011-W30", "sku": "A", "kind": "data_revision", "magnitude": 0.5,
         "weeks": 2},
        {"id": "p", "cycle": "2011-W36", "sku": "A", "kind": "price_change", "magnitude": -0.1,
         "weeks": 0},
        {"id": "m", "cycle": "2011-W32", "sku": "", "kind": "model_bump", "magnitude": None,
         "weeks": 0},
    ])  # fmt: skip
    decoys = pd.DataFrame([
        {"id": "d0", "cycle": "2011-W36", "sku": "A", "kind": "price_change", "magnitude": 0.0,
         "week": ""},
        {"id": "d1", "cycle": "2011-W36", "sku": "A", "kind": "data_revision", "magnitude": 0.4,
         "week": "2011-W31"},
        {"id": "d2", "cycle": "2011-W36", "sku": "B", "kind": "data_revision", "magnitude": 0.4,
         "week": "2011-W30"},  # B sold 0 there: delta 0, no edge
    ])  # fmt: skip
    a = change_alters(sales, prices, changes, "2011-W38", ["A", "B"], decoys=decoys)
    rev = a.loc[a["id"] == "r"]
    assert list(rev["week"]) == ["2011-W28", "2011-W29"] and (rev["delta"] == 5.0).all()
    pc = a.loc[a["id"] == "p"]
    assert list(pc["week"]) == ["2011-W35", "2011-W36", "2011-W37"]
    assert np.allclose(pc["delta"], -0.2) and (pc["input"] == "price").all()
    assert set(a["id"]) == {"r", "p", "d1"}  # no edge for the bump, +0% price or a 0-unit week
    d1 = a.loc[a["id"] == "d1"]
    assert list(d1["week"]) == ["2011-W31"] and float(d1["delta"].iloc[0]) == 4.0
    assert bool(a["own_sku"].all())
    assert all(week_monday(w) <= last_known_week("2011-W38") for w in a["week"])


def test_change_alters_on_the_real_plan(weekly) -> None:
    """Every planned data_revision and price_change alters >= 1 week of its own SKU (G2)."""
    sales, prices, skus = weekly
    cycles = [c.id for c in planning_cycles(CFG.cycles, CFG.model)]
    changes = plan_changes(skus, cycles, CFG.simulation, sales=sales)
    a = change_alters(sales, prices, changes, cycles[-1], skus)
    real = changes.loc[changes["kind"] != "model_bump", "id"]
    assert set(real) == set(a["id"]) and bool(a["own_sku"].all())
    rev = changes.loc[changes["kind"] == "data_revision"]
    assert (a["input"] == "qty").sum() == int(rev["weeks"].sum())
    assert all(week_monday(w) <= last_known_week(cycles[-1]) for w in a["week"])


# ---------------------------------------------------------------- explain/change_lineage


@pytest.fixture()
def lineage_fixture() -> Iterator[relate.Connection]:
    """The fixture graph plus Driver read windows (load/drivers)."""
    conn = open_store()
    load_fixture(conn)
    reads = driver_reads(CFG.model)
    rows = [{"name": d, "sources": [], **({"read_anchor": r.read_anchor, "read_from": r.read_from,
             "read_to": r.read_to} if (r := reads.get(d)) else
             {"read_anchor": None, "read_from": None, "read_to": None})}
            for d in ("lag_1", "lag_52", "rolling_4", "price", "week_of_year", "theme_momentum",
                      "OTHER")]  # fmt: skip
    run_query(conn, "load/drivers", {"rows": rows})
    yield conn
    conn.close()


def _alters(conn: relate.Connection, cid: str, weeks: list[str]) -> None:
    rows = [{"id": cid, "week": w, "delta": 0.1} for w in weeks]
    run_query(conn, "load/change_alters", {"rows": rows})


def _params(week: str = "2011-W32", sku: str = "85123A") -> dict[str, object]:
    return {"sku": sku, "week": week, "c1": C1, "c2": C2, "eps": EPS}


def test_lineage_needs_an_altered_read_week(lineage_fixture: relate.Connection) -> None:
    conn = lineage_fixture
    pid = "chg-2011-W31-price-85123A"
    assert explain_pair_lineage(conn, "85123A", "2011-W32", C1, C2, EPS).silent  # no ALTERS
    _alters(conn, pid, ["2011-W29"])  # before L: price reads L only
    assert explain_pair_lineage(conn, "85123A", "2011-W32", C1, C2, EPS).silent
    _alters(conn, pid, ["2011-W30"])  # L of 2011-W31
    ex = explain_pair_lineage(conn, "85123A", "2011-W32", C1, C2, EPS)
    assert ex.top(1) == [PRICE] and ex.causes[0].driver == "price"
    # same driver rows, factors, sources and overrides as explain/change
    old = run_query(conn, "explain/change", {k: v for k, v in _params().items() if k != "eps"})
    new = lineage_rows(conn, _params())
    strip = [{k: v for k, v in r.items() if k != "changes"} for r in old]
    assert strip == [{k: v for k, v in r.items() if k != "changes"} for r in new]
    # epsilon: a threshold above the price delta (|-0.45|) drops the attribution
    high = explain_pair_lineage(conn, "85123A", "2011-W32", C1, C2, 0.5)
    assert high.silent
    assert explain_pair(conn, "85123A", "2011-W32", C1, C2).top(1) == [PRICE]


def test_explain_change_groups_by_change_with_the_reads_flag(
    lineage_fixture: relate.Connection,
) -> None:
    """Presentation (v1 unchanged): the 22423 revision is named by lag_1 and rolling_4 rows
    but listed once; with an ALTERS edge on 2011-W29 (inside rolling_4's window L-3..L, outside
    lag_1's L, L = 2011-W30 for target W32) only rolling_4 reads the changed weeks, and it is
    listed first. The flag is the week test alone: with eps above rolling_4's |delta| (0.030)
    v2 no longer names the revision there, and the flag stays true."""
    from forecasttrail.agent.tools import explain_change  # noqa: PLC0415

    conn = lineage_fixture
    rev = "Simulated: week 2011-W29 sales of 22423 revised up 40%"

    def via() -> list[tuple[str, bool | None]]:
        e = explain_change(conn, "22423", "2011-W32", C1, C2, "v1")
        assert [c.description for c in e.changes] == [rev]  # once, not once per driver
        assert sum(rev in str(d.model_dump()) for d in e.drivers) == 0
        return [(r.driver, r.reads_changed_weeks) for r in e.changes[0].reached_via]

    assert via() == [("lag_1", False), ("rolling_4", False)]  # no ALTERS yet
    _alters(conn, "chg-2011-W31-rev-22423", ["2011-W29"])
    assert via() == [("rolling_4", True), ("lag_1", False)]
    rows = {r["driver"]: r for r in lineage_rows(conn, _params(sku="22423"))}
    assert abs(math.log(rows["rolling_4"]["factor"])) > EPS  # v2 at the configured eps names it
    assert [i.description for i in change_items(rows["rolling_4"])] == [rev]
    high = 0.04
    assert abs(math.log(rows["rolling_4"]["factor"])) <= high
    above = lineage_rows(conn, {**_params(sku="22423"), "eps": high})
    assert not any(change_items(r) for r in above)  # v2 silent: |delta| <= eps
    assert via() == [("rolling_4", True), ("lag_1", False)]  # still reads the changed weeks


def test_alters_after_c2_last_known_week_changes_nothing(
    lineage_fixture: relate.Connection,
) -> None:
    """Leakage (ADR-0022 section 5): read windows end at or before c2's last known week, so an
    ALTERS edge on a later week (price changes persist) never matches."""
    conn = lineage_fixture
    pid, rid = "chg-2011-W31-price-85123A", "chg-2011-W31-rev-22423"
    _alters(conn, pid, ["2011-W30"])
    _alters(conn, rid, ["2011-W29"])
    weeks = ["2011-W32", "2011-W33", "2011-W34"]
    before = {(s, w): lineage_rows(conn, _params(w, s)) for s in ("85123A", "22423") for w in weeks}
    _alters(conn, pid, ["2011-W31", "2011-W32", "2011-W33", "2011-W35"])
    _alters(conn, rid, ["2011-W31", "2011-W34"])
    after = {(s, w): lineage_rows(conn, _params(w, s)) for s in ("85123A", "22423") for w in weeks}
    assert before == after
    assert any(r["changes"] for rows in before.values() for r in rows)


def test_no_features_or_forecast_query_reads_lineage() -> None:
    """ALTERS, the Driver read_* properties (ADR-0022) and MOVED with its effect (ADR-0023) are
    explanation-time facts."""
    root = CFG.paths.queries_dir
    files = [*root.glob("features/**/*.cypher"), *root.glob("forecast/**/*.cypher")]
    assert files
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert "ALTERS" not in text and "read_" not in text, f
        assert "MOVED" not in text and "effect" not in text, f


# ---------------------------------------------------------------- built store: G2 + goldens


def _simulated(built_store: relate.Connection) -> None:
    if not run_query(built_store, "sim/planners"):
        pytest.skip("no simulation in the built store (run `ft build --step simulation`)")
    if not run_query(built_store, "sim/change_alters"):
        pytest.skip("the built store predates ADR-0022 (no ALTERS edges): rebuild it")


def test_built_store_alters_match_the_diff(built_store: relate.Connection, weekly) -> None:
    """Gate G2 on the store: the ALTERS edges are exactly the diff, every real data or price
    change has one, the model_bump none, all on the AFFECTS SKU, none after the last cycle's
    last known week; Driver read properties are those of driver_reads."""
    _simulated(built_store)
    sales, prices, skus = weekly
    gt = CFG.paths.ground_truth_dir / CHANGES_CSV
    changes = read_changes_csv(gt)
    cycles = [c.id for c in planning_cycles(CFG.cycles, CFG.model)]
    stored = pd.DataFrame(run_query(built_store, "sim/change_alters"))
    diff = change_alters(sales, prices, changes, cycles[-1], skus)
    got = pd.DataFrame(stored[["id", "week"]]).sort_values(by=["id", "week"]).reset_index(drop=True)
    want = pd.DataFrame(diff[["id", "week"]]).sort_values(by=["id", "week"]).reset_index(drop=True)
    pd.testing.assert_frame_equal(got, want)
    real = changes.loc[changes["kind"].isin(["data_revision", "price_change"])]
    assert set(real["id"]) == set(stored["id"])
    owner = dict(zip(real["id"], real["sku"].astype(str), strict=True))
    assert all(owner[i] == s for i, s in zip(stored["id"], stored["sku"], strict=True))
    lw = last_known_week(cycles[-1])
    assert all(week_monday(w) <= lw for w in stored["week"])
    reads = driver_reads(CFG.model)
    for r in run_query(built_store, "explain/driver_reads"):
        d = reads.get(r["name"])
        want = (d.read_anchor, d.read_from, d.read_to) if d else (None, None, None)
        assert (r["read_anchor"], r["read_from"], r["read_to"]) == want, r["name"]


@pytest.mark.parametrize("name", sorted(CASES))
def test_built_store_lineage_goldens(built_store: relate.Connection, name: str) -> None:
    """queries/golden/lineage_*.json (tests/goldens_lineage.py) on the built store."""
    _simulated(built_store)
    want = json.loads(golden_path(name).read_text(encoding="utf-8"))
    assert _close(compute(built_store, name), want)


def _close(got: object, want: object) -> bool:
    if isinstance(want, dict):
        return (
            isinstance(got, dict)
            and set(got) == set(want)
            and all(_close(got[k], want[k]) for k in want)
        )
    if isinstance(want, list):
        return (
            isinstance(got, list)
            and len(got) == len(want)
            and all(_close(a, b) for a, b in zip(got, want, strict=True))
        )
    if isinstance(want, float):
        return isinstance(got, float) and abs(got - want) <= 1e-6
    return got == want


def test_goldens_exist() -> None:
    missing = [n for n in CASES if not Path(golden_path(n)).is_file()]
    assert not missing, f"missing goldens: {missing} (run python -m tests.goldens_lineage)"
