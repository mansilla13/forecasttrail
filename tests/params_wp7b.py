"""EXPLAIN parameters for the WP7b queries (agent/scope_*, agent/check_*). Merged by
tests/query_params.py."""

from __future__ import annotations

from datetime import date
from typing import Any

PARAMS: dict[str, Any] = {
    "offset": 0,
    "cycle": "2011-W31",
    "to": date(2011, 12, 31),
}
