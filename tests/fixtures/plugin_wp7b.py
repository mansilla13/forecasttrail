"""pytest plugin (WP7b): a fixture store with out-of-scope products, store fingerprints."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import relate

from forecasttrail.graph import open_store, run_query, transaction
from tests.fixtures.trail import write_fixture_store

# A product that exists but is neither in the forecast set nor a launch with a cold start.
OUTSIDE_SKU = "99001"


@pytest.fixture(scope="session")
def scope_store_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The fixture graph plus OUTSIDE_SKU (a known product with no forecast)."""
    path = write_fixture_store(tmp_path_factory.mktemp("wp7b") / "scope")
    conn = open_store(path)
    try:
        row = {
            "sku": OUTSIDE_SKU,
            "description": "OUT OF SCOPE TEST ITEM",
            "price_band": 1,
            "launch_price": 1.0,
            "first_sale": date(2010, 2, 1),
            "curve_complete": date(2010, 3, 29),
            "is_launch": False,
        }
        with transaction(conn) as tx:
            run_query(tx, "load/products", {"rows": [row]})
    finally:
        conn.close()
    return path


def property_checksum(conn: relate.Connection) -> str:
    """SHA-256 over every node (labels, properties) and relationship (type, ends, properties)."""
    nodes = conn.execute("MATCH (n) RETURN labels(n) AS l, properties(n) AS p").fetchall()
    rels = conn.execute(
        "MATCH (a)-[r]->(b) RETURN type(r) AS t, properties(a) AS a, properties(b) AS b, "
        "properties(r) AS p"
    ).fetchall()

    def canon(rows: list[Any]) -> list[str]:
        return sorted(json.dumps(dict(r), sort_keys=True, default=str) for r in rows)

    h = hashlib.sha256()
    for line in [*canon(nodes), "--", *canon(rels)]:
        h.update(line.encode())
    return h.hexdigest()


def store_snapshot(path: Path) -> dict[str, Any]:
    """Counts per label / type + property checksum, read through a read-only connection."""
    from forecasttrail.graph.build import store_counts  # noqa: PLC0415

    conn = open_store(path, read_only=True)
    try:
        return {"counts": store_counts(conn), "checksum": property_checksum(conn)}
    finally:
        conn.close()
