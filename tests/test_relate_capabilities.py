"""Pin the Relate behaviors the design depends on (relate-db 1.5.0).

If a Relate upgrade changes any of these, CI fails here first, not in the demo.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import relate

from forecasttrail.graph import open_store, transaction
from tests.conftest import DIMS

PRODUCTS = [
    {
        "sku": "A",
        "first_sale": date(2010, 5, 1),
        "cc": date(2010, 6, 26),
        "lp": 2.0,
        "band": 2,
        "emb": [1.0, 0.0, 0.0],
    },
    {
        "sku": "B",
        "first_sale": date(2010, 9, 1),
        "cc": date(2010, 10, 27),
        "lp": 2.5,
        "band": 2,
        "emb": [0.9, 0.1, 0.0],
    },
    {
        "sku": "C",
        "first_sale": date(2011, 3, 1),
        "cc": date(2011, 4, 26),
        "lp": 4.0,
        "band": 3,
        "emb": [0.95, 0.05, 0.0],
    },
    {
        "sku": "D",
        "first_sale": date(2010, 1, 1),
        "cc": date(2010, 2, 26),
        "lp": 9.0,
        "band": 5,
        "emb": [0.0, 1.0, 0.0],
    },
    # E launched before C, but its 8-week curve completes after C's launch: not an eligible analog
    {
        "sku": "E",
        "first_sale": date(2011, 2, 1),
        "cc": date(2011, 3, 29),
        "lp": 3.0,
        "band": 3,
        "emb": [0.97, 0.03, 0.0],
    },
]


def _load_products(conn: relate.Connection) -> None:
    conn.execute(
        "UNWIND $rows AS r CREATE (:Product {sku: r.sku, first_sale: r.first_sale, "
        "curve_complete: r.cc, launch_price: r.lp, price_band: r.band, "
        "desc_emb: vector(r.emb, $dims, FLOAT32)})",
        {"rows": PRODUCTS, "dims": DIMS},
    )


def test_unique_constraint_blocks_duplicates(mem: relate.Connection) -> None:
    mem.execute("CREATE (:Product {sku: 'X'})")
    with pytest.raises(relate.IntegrityError):
        mem.execute("CREATE (:Product {sku: 'X'})")


def test_vector_search_with_date_filter_excludes_future_and_self(mem: relate.Connection) -> None:
    _load_products(mem)
    rows = mem.execute(
        "MATCH (n:Product {sku: 'C'}) MATCH (p:Product) "
        "SEARCH p IN (VECTOR INDEX product_desc FOR n.desc_emb WHERE p.first_sale < $launch LIMIT 3) "
        "SCORE AS s RETURN p.sku AS sku ORDER BY s DESC",
        {"launch": date(2011, 3, 1)},
    ).fetchall()
    skus = [r["sku"] for r in rows]
    assert "C" not in skus  # the new product itself
    assert skus[:2] == ["E", "A"]  # most similar earlier launches first (first_sale filter only)


def test_vector_filter_on_curve_complete_is_inclusive_range(mem: relate.Connection) -> None:
    """Leakage rule L-b: eligible iff curve_complete <= launch (inclusive), inside SEARCH."""
    _load_products(mem)
    query = (
        "MATCH (n:Product {sku: 'C'}) MATCH (p:Product) "
        "SEARCH p IN (VECTOR INDEX product_desc FOR n.desc_emb "
        "WHERE p.curve_complete <= $launch LIMIT 10) SCORE AS s RETURN p.sku AS sku"
    )
    skus = {r["sku"] for r in mem.execute(query, {"launch": date(2011, 3, 1)}).fetchall()}
    assert skus == {"A", "B", "D"}  # E (curve completes 2011-03-29) and C itself excluded
    on_boundary = mem.execute(query, {"launch": date(2011, 3, 29)}).fetchall()
    assert "E" in {r["sku"] for r in on_boundary}


def test_log_price_distance_in_cypher(mem: relate.Connection) -> None:
    """ADR-0005 scoring uses log(); pin that Relate evaluates it as the natural log."""
    _load_products(mem)
    row = mem.execute(
        "MATCH (a:Product {sku: 'A'}), (c:Product {sku: 'C'}) "
        "RETURN abs(log(a.launch_price / c.launch_price)) AS d"
    ).single()
    assert row["d"] == pytest.approx(0.6931471805599453)


def test_vector_filter_rejects_not_equal(mem: relate.Connection) -> None:
    _load_products(mem)
    with pytest.raises(relate.Error):
        mem.execute(
            "MATCH (n:Product {sku: 'C'}) MATCH (p:Product) "
            "SEARCH p IN (VECTOR INDEX product_desc FOR n.desc_emb WHERE p.launch_price <> 3.0 LIMIT 3) "
            "SCORE AS s RETURN p.sku"
        ).fetchall()


def test_quantified_path_follows_revision_chain(mem: relate.Connection) -> None:
    mem.execute(
        "CREATE (:Forecast {id:'f3', cycle:'2011-W32'})-[:REVISES]->"
        "(:Forecast {id:'f2', cycle:'2011-W31'})-[:REVISES]->(:Forecast {id:'f1', cycle:'2011-W30'})"
    )
    row = mem.execute(
        "MATCH (a:Forecast {id:'f3'})-[:REVISES]->+(b:Forecast {cycle:'2011-W30'}) RETURN b.id AS id"
    ).single()
    assert row["id"] == "f1"


def test_transaction_rolls_back_on_error(mem: relate.Connection) -> None:
    with pytest.raises(RuntimeError), transaction(mem):
        mem.execute("CREATE (:Planner {name: 'ana'})")
        raise RuntimeError("boom")
    assert mem.execute("MATCH (p:Planner) RETURN count(p) AS n").single()["n"] == 0


def test_single_writer_per_directory_store(dir_store: Path) -> None:
    first = open_store(dir_store)
    try:
        with pytest.raises(relate.Error):
            open_store(dir_store)
    finally:
        first.close()


def test_single_file_store_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "trail.rl"
    conn = open_store(path)
    conn.execute("CREATE (:Cycle {id: '2011-W30'})")
    conn.close()
    reader = open_store(path, read_only=True)
    assert reader.execute("MATCH (c:Cycle) RETURN c.id AS id").single()["id"] == "2011-W30"
    reader.close()


def test_arrow_dataframe_export(mem: relate.Connection) -> None:
    _load_products(mem)
    df = mem.execute("MATCH (p:Product) RETURN p.sku AS sku, p.price_band AS band").to_df()
    assert sorted(df["sku"]) == ["A", "B", "C", "D", "E"]
