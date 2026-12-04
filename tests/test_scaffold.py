"""Config loads, schema is idempotent, every query file compiles against the schema."""

from __future__ import annotations

from datetime import date

import pytest
import relate

from forecasttrail.config import get_config
from forecasttrail.graph import apply_schema, load_query, run_query

# Dummy values for every parameter used in queries/*.cypher (EXPLAIN only plans, never runs).
PARAMS = {
    "sku": "A",
    "week": "2011-W35",
    "c1": "2011-W30",
    "c2": "2011-W31",
    "new": "A",
    "launch": date(2011, 3, 1),
    "launch_week": 70,
    "launch_week_plus_1": 71,
    "w_theme": 0.05,
    "w_price": 0.1,
    "k": 10,
    "from": date(2011, 1, 1),
    "as_of": date(2011, 2, 1),
    "dims": 3,
    # one row carrying every key used by queries/load/*.cypher
    "rows": [
        {
            "sku": "A",
            "description": "WHITE HEART",
            "price_band": 1,
            "launch_price": 1.0,
            "first_sale": date(2011, 1, 3),
            "curve_complete": date(2011, 2, 28),
            "is_launch": False,
            "emb": [0.1, 0.2, 0.3],
            "name": "HEART",
            "keywords": ["HEART"],
            "theme": "HEART",
            "iso": "2011-W01",
            "start": date(2011, 1, 3),
            "id": "12346",
            "country": "United Kingdom",
            "week_iso": "2011-W01",
            "qty": 1,
            "revenue": 1.0,
            "price": 1.0,
            "customer_id": "12346",
            "first_week": "2011-W01",
            "n_orders": 1,
        }
    ],
}


def test_config_paths_are_absolute() -> None:
    cfg = get_config()
    assert cfg.paths.queries_dir.is_absolute()
    assert cfg.paths.committed_store.suffix == ".rl"


def test_schema_is_idempotent(mem: relate.Connection) -> None:
    assert apply_schema(mem, dims=3) > 0  # second run on the same store must not fail


def test_meta_counts_runs_on_empty_store(mem: relate.Connection) -> None:
    assert run_query(mem, "meta/counts") == []


QUERY_FILES = sorted(
    str(p.relative_to(get_config().paths.queries_dir).with_suffix(""))
    for p in get_config().paths.queries_dir.rglob("*.cypher")
    if p.parent.name != "schema"
)


@pytest.mark.parametrize("name", QUERY_FILES)
def test_query_file_compiles(mem: relate.Connection, name: str) -> None:
    mem.execute("EXPLAIN " + load_query(name), PARAMS).fetchall()
