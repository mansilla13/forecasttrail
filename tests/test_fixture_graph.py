"""SEAM fixture graph: schema-correct across all three layers; draft queries meet their
column contracts (docs/plan.md §3) on it."""

from __future__ import annotations

import itertools
import math
from pathlib import Path

import relate

from forecasttrail.graph import open_store, run_query
from forecasttrail.graph.build import store_counts
from forecasttrail.graph.checks import DATE_PROPERTIES, non_date_temporals, temporal_properties
from tests.fixtures.trail import fixture_rows, write_fixture_store

SKU, WEEK, C1, C2 = "85123A", "2011-W32", "2011-W30", "2011-W31"


def _rows(conn: relate.Connection, cypher: str) -> list[dict]:
    return [dict(r) for r in conn.execute(cypher).fetchall()]


def test_fixture_covers_every_label_and_type(fixture_graph: relate.Connection) -> None:
    counts = store_counts(fixture_graph)
    assert set(counts["nodes"]) == {
        "Product", "Theme", "Customer", "Week", "Cycle", "Forecast", "Driver", "Source",
        "Change", "Override", "Planner",
    }  # fmt: skip
    assert set(counts["relationships"]) == {
        "HAS_THEME", "BOUGHT", "SOLD", "FOR", "IN_CYCLE", "TARGETS", "REVISES", "DRIVEN_BY",
        "COMPUTED_FROM", "IN_SOURCE", "AFFECTS", "MADE", "ADJUSTS", "BASED_ON",
    }  # fmt: skip
    assert non_date_temporals(fixture_graph) == []
    found = {(p.owner, p.key) for p in temporal_properties(fixture_graph)}
    assert set(DATE_PROPERTIES) <= found  # incl. Cycle.as_of


def test_fixture_forecast_contract(fixture_graph: relate.Connection) -> None:
    rows = _rows(
        fixture_graph,
        "MATCH (f:Forecast) RETURN f.id AS id, f.sku AS sku, f.cycle AS cycle, "
        "f.target_week AS tw, f.kind AS kind, f.horizon AS h, f.value AS v, "
        "f.p10 AS p10, f.p90 AS p90",
    )
    assert {r["kind"] for r in rows} == {"statistical", "cold_start"}
    for r in rows:
        assert r["id"] == f"{r['sku']}:{r['cycle']}:{r['tw']}"
        assert r["p10"] <= r["v"] <= r["p90"]
        assert 1 <= r["h"] <= (4 if r["kind"] == "statistical" else 8)
    # statistical forecasts have IN_CYCLE; cold-start ones have BASED_ON analogs
    assert (
        _rows(
            fixture_graph,
            "MATCH (f:Forecast {kind: 'statistical'}) WHERE NOT (f)-[:IN_CYCLE]->(:Cycle) "
            "RETURN f.id AS id",
        )
        == []
    )
    assert (
        _rows(
            fixture_graph,
            "MATCH (f:Forecast {kind: 'cold_start'}) WHERE NOT (f)-[:BASED_ON]->(:Product) "
            "RETURN f.id AS id",
        )
        == []
    )


def test_statistical_forecasts_have_exactly_one_in_cycle(fixture_graph: relate.Connection) -> None:
    rows = _rows(
        fixture_graph,
        "MATCH (f:Forecast {kind: 'statistical'}) OPTIONAL MATCH (f)-[:IN_CYCLE]->(c:Cycle) "
        "RETURN f.id AS id, f.cycle AS cycle, collect(c.id) AS cycles",
    )
    assert len(rows) == 16
    assert all(r["cycles"] == [r["cycle"]] for r in rows)


def test_cold_start_forecasts_have_no_in_cycle(fixture_graph: relate.Connection) -> None:
    rows = _rows(
        fixture_graph,
        "MATCH (f:Forecast {kind: 'cold_start'})-[:FOR]->(p:Product) "
        "OPTIONAL MATCH (f)-[r:IN_CYCLE]->() "
        "RETURN f.id AS id, f.cycle AS cycle, p.first_sale AS first_sale, count(r) AS n_in_cycle, "
        "COUNT { (f)-[:TARGETS]->(:Week) } AS n_targets, "
        "COUNT { (f)-[:BASED_ON]->(:Product) } AS n_based_on",
    )
    assert len(rows) == 2
    for r in rows:
        assert r["n_in_cycle"] == 0
        assert r["n_targets"] == 1 and r["n_based_on"] >= 1
        y, w, _ = r["first_sale"].isocalendar()
        assert r["cycle"] == f"{y}-W{w:02d}"  # cycle = launch week ISO id


def test_explain_change_top3_has_no_ties(fixture_graph: relate.Connection) -> None:
    """Per-driver deltas are distinct, so the top 3 (and a WP5 golden) is deterministic."""
    rows = run_query(
        fixture_graph, "explain/change", {"sku": SKU, "week": WEEK, "c1": C1, "c2": C2}
    )
    assert [r["driver"] for r in rows] == ["price", "lag_1", "rolling_4"]
    deltas = [abs(math.log(r["factor"])) for r in rows]
    assert all(a - b > 0.01 for a, b in itertools.pairwise(deltas))


def test_fixture_shap_adds_up(fixture_graph: relate.Connection) -> None:
    rows = _rows(
        fixture_graph,
        "MATCH (c:Cycle)<-[:IN_CYCLE]-(f:Forecast)-[d:DRIVEN_BY]->(:Driver) "
        "RETURN f.id AS id, f.value AS v, c.base_value AS base, sum(d.shap) AS s, count(d) AS n",
    )
    assert rows
    for r in rows:
        assert r["n"] == 6  # top 5 + OTHER
        assert math.isclose(r["base"] + r["s"], math.log(r["v"]), abs_tol=1e-9)


def test_write_fixture_store_round_trips(tmp_path: Path) -> None:
    path = write_fixture_store(tmp_path / "fixture.rl")
    write_fixture_store(path)  # idempotent: MERGE everywhere
    conn = open_store(path, read_only=True)
    try:
        n = sum(len(v) for k, v in fixture_rows().items() if k == "fixture/forecasts")
        assert store_counts(conn)["nodes"]["Forecast"] == n
    finally:
        conn.close()


# ---------------------------------------------------------------- draft queries vs contracts


def test_explain_history_contract(fixture_graph: relate.Connection) -> None:
    rows = run_query(fixture_graph, "explain/history", {"sku": SKU, "week": WEEK})
    assert rows and all(list(r) == ["cycle", "value", "p10", "p90"] for r in rows)
    assert [r["cycle"] for r in rows] == [C2, C1]


def test_explain_change_contract(fixture_graph: relate.Connection) -> None:
    rows = run_query(
        fixture_graph, "explain/change", {"sku": SKU, "week": WEEK, "c1": C1, "c2": C2}
    )
    assert rows
    assert all(list(r) == ["driver", "factor", "source", "changes", "overrides"] for r in rows)
    price = next(r for r in rows if r["driver"] == "price")
    assert price["source"] == "price_list"
    assert price["changes"] == ["Simulated: list price of 85123A raised 10%"]
    assert price["overrides"] == ["Olivia: promo expected"]
    assert math.isclose(price["factor"], math.exp(-0.35 - 0.10))


def test_fva_by_planner_contract(fixture_graph: relate.Connection) -> None:
    """Hand-computed (value = exp(base_value + sum(top5) + 0.02 * h), qty = SOLD on 2011-W32):
    Olivia, promo expected:
      22423:2011-W30:2011-W32  v = exp(2.10 + 0.32 + 0.04) = 11.704812, qty 8, delta_pct +0.15
        err_model = 3.704812, err_final = |11.704812 * 1.15 - 8| = 5.4605338
      85123A:2011-W31:2011-W32 v = exp(2.15 + 0.72 + 0.02) = 17.993310, qty 13, delta_pct +0.20
        err_model = 4.993310, err_final = |17.993310 * 1.20 - 13| = 8.591972
      mae_model = (3.704812 + 4.993310) / 2 = 4.349061
      mae_final = (5.4605338 + 8.591972) / 2 = 7.0262529, fva = -2.6771919
    Sam, stock risk:
      22423:2011-W31:2011-W32  v = exp(2.15 + 0.59 + 0.02) = 15.799843, qty 8, delta_pct -0.25
        mae_model = 7.799843, mae_final = |15.799843 * 0.75 - 8| = 3.84988225, fva = 3.94996075
    """
    rows = run_query(fixture_graph, "fva/by_planner")
    cols = ["planner", "reason", "n", "mae_model", "mae_final", "fva"]
    assert rows and all(list(r) == cols for r in rows)
    got = {(r["planner"], r["reason"]): r for r in rows}
    want = {
        ("Olivia", "promo expected"): (2, 4.349061, 7.0262529, -2.6771919),
        ("Sam", "stock risk"): (1, 7.799843, 3.84988225, 3.94996075),
    }
    assert set(got) == set(want)
    for key, (n, mae_model, mae_final, fva) in want.items():
        r = got[key]
        assert r["n"] == n
        assert math.isclose(r["mae_model"], mae_model, rel_tol=1e-6)
        assert math.isclose(r["mae_final"], mae_final, rel_tol=1e-6)
        assert math.isclose(r["fva"], fva, rel_tol=1e-6)
    assert [r["planner"] for r in rows] == ["Olivia", "Sam"]  # ORDER BY fva
