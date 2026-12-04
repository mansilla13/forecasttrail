from __future__ import annotations

import zlib
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
import relate

from forecasttrail.config import get_config, get_themes
from forecasttrail.graph import apply_schema, open_store, run_query
from forecasttrail.graph.build import (
    BaseFrames,
    base_paths,
    build_base,
    read_frames,
    slice_frames,
)

# Per-track fixture modules: every tests/fixtures/plugin_*.py is a pytest plugin, so tracks add
# fixtures by adding a file instead of editing this conftest.
pytest_plugins = sorted(
    f"tests.fixtures.{p.stem}" for p in (Path(__file__).parent / "fixtures").glob("plugin_*.py")
)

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


# ---------------------------------------------------------------- WP2 base-graph fixtures

FIXTURE_DIMS = 16  # hashed bag-of-words vectors: no model download in CI
FIXTURE_LAUNCHES = 30  # test-split launch SKUs in the fixture slice
FIXTURE_OLD = 120  # pre-launch-era products (eligible analogs)


def hash_embed(descriptions: list[str], dims: int = FIXTURE_DIMS) -> np.ndarray:
    """Deterministic stand-in for fastembed: hashed bag of words, never the zero vector."""
    out = np.full((len(descriptions), dims), 1e-3, dtype=np.float32)
    for i, desc in enumerate(descriptions):
        for word in desc.upper().split():
            out[i, zlib.crc32(word.encode()) % dims] += 1.0
    return out


@pytest.fixture(scope="session")
def full_frames() -> BaseFrames:
    return read_frames(get_config().paths.processed_dir)


def fixture_skus(frames: BaseFrames) -> list[str]:
    """A small real slice: some test-split launches plus older products they can match."""
    launches = frames.launch_set[frames.launch_set["split"] == "test"]["sku"]
    launches = sorted(launches.astype(str).tolist())[:FIXTURE_LAUNCHES]
    products = frames.products.sort_values("first_sale", kind="stable")
    old = products[~products["is_launch"]]["sku"].astype(str).tolist()
    step = max(1, len(old) // FIXTURE_OLD)
    return launches + old[::step][:FIXTURE_OLD]


@pytest.fixture(scope="session")
def fixture_frames(full_frames: BaseFrames, tmp_path_factory: pytest.TempPathFactory) -> BaseFrames:
    """Parquet slice written to disk and read back through the same reader as the real build."""
    sliced = slice_frames(full_frames, fixture_skus(full_frames))
    out = tmp_path_factory.mktemp("processed_slice")
    for key, path in base_paths(out).items():
        getattr(sliced, key).to_parquet(path, index=False)
    return read_frames(out)


@pytest.fixture(scope="session")
def fixture_store(fixture_frames: BaseFrames) -> Iterator[relate.Connection]:
    """In-memory store built from the parquet slice with the real build code."""
    conn = open_store()
    apply_schema(conn, dims=FIXTURE_DIMS)
    build_base(
        conn,
        fixture_frames,
        themes=get_themes(),
        embed=hash_embed,
        dims=FIXTURE_DIMS,
        batch_size=get_config().build.batch_size,
    )
    yield conn
    conn.close()


@pytest.fixture(scope="session")
def built_store() -> Iterator[relate.Connection]:
    """The real store from `ft build --step base` (read-only); skipped when it doesn't exist."""
    path = get_config().paths.working_store
    if not (path / "manifest.json").is_file():
        pytest.skip(f"no built store at {path} (run `make build`)")
    conn = open_store(path, read_only=True)
    if not run_query(conn, "meta/counts"):
        conn.close()
        pytest.skip(f"store at {path} is empty (run `make build`)")
    yield conn
    conn.close()
