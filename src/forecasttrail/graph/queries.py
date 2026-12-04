"""Named Cypher queries: one `.cypher` file per query under queries/, always parameterized.

Never build Cypher with string formatting from user or LLM input; pass parameters.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
import relate

from forecasttrail.config import get_config


def _queries_dir() -> Path:
    return get_config().paths.queries_dir


@lru_cache(maxsize=128)
def load_query(name: str) -> str:
    """Load queries/<name>.cypher (name may include a subfolder, e.g. 'explain/change')."""
    path = _queries_dir() / f"{name}.cypher"
    if not path.is_file():
        raise FileNotFoundError(f"No query file: {path}")
    return path.read_text(encoding="utf-8").strip().rstrip(";")


def run_query(
    conn: relate.Connection, name: str, params: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Run a named query and return plain dict rows."""
    return [dict(row) for row in conn.execute(load_query(name), params or {}).data()]


def run_query_df(
    conn: relate.Connection, name: str, params: dict[str, Any] | None = None
) -> pd.DataFrame:
    """Run a named query and return a pandas DataFrame (via Arrow)."""
    cursor = conn.execute(load_query(name), params or {})
    return cursor.to_df()
