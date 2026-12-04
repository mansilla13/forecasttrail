from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
import relate

from forecasttrail.graph import apply_schema, open_store

DIMS = 3  # tiny vectors keep tests fast; production uses settings.embeddings.dimensions


@pytest.fixture
def mem() -> Iterator[relate.Connection]:
    """Empty in-memory store with the full schema (3-d vectors)."""
    conn = open_store()
    apply_schema(conn, dims=DIMS)
    yield conn
    conn.close()


@pytest.fixture
def dir_store(tmp_path: Path) -> Path:
    """Path for a fresh directory store."""
    return tmp_path / "store"
