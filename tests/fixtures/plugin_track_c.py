"""pytest plugin (Track C, WP7a): fixture stores and a fake embedder for the agent tests."""

from __future__ import annotations

import zlib
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import pytest
import relate

from forecasttrail.graph import open_store
from tests.fixtures.trail import DIMS, load_fixture, write_fixture_store


def fake_embed_texts(texts: list[str]) -> np.ndarray:
    """Same hashed bag of words as the fixture's Product.desc_emb (DIMS dims, no download)."""
    out = np.full((len(texts), DIMS), 1e-3, dtype=np.float32)
    for i, text in enumerate(texts):
        for word in text.upper().split():
            out[i, zlib.crc32(word.encode()) % DIMS] += 1.0
    return out


@pytest.fixture
def fake_embed() -> Callable[[list[str]], np.ndarray]:
    return fake_embed_texts


@pytest.fixture(scope="session")
def fixture_store_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The fixture graph written to a directory store (opened read-only by the tests)."""
    return write_fixture_store(tmp_path_factory.mktemp("track_c") / "fixture")


@pytest.fixture
def ro_fixture(fixture_store_path: Path) -> Iterator[relate.Connection]:
    """Read-only connection on the fixture store (what the planner agent and MCP server use)."""
    conn = open_store(fixture_store_path, read_only=True)
    yield conn
    conn.close()


@pytest.fixture
def rw_fixture() -> Iterator[relate.Connection]:
    """Fresh writable in-memory fixture graph (for record_override and the guard's rollback)."""
    conn = open_store()
    load_fixture(conn)
    yield conn
    conn.close()
