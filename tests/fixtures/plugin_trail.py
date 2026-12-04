"""pytest plugin (loaded by tests/conftest.py): the SEAM fixture graph as a fixture."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import relate

from forecasttrail.graph import open_store
from tests.fixtures.trail import load_fixture


@pytest.fixture(scope="session")
def fixture_graph() -> Iterator[relate.Connection]:
    """In-memory store with the tiny three-layer graph from tests/fixtures/trail.py."""
    conn = open_store()
    load_fixture(conn)
    yield conn
    conn.close()
