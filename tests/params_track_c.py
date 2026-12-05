"""EXPLAIN parameters for queries/agent/* (Track C, WP7a). Merged by tests/query_params.py."""

from __future__ import annotations

from typing import Any

PARAMS: dict[str, Any] = {
    "target_week": "2011-W32",
    "planner": "Olivia",
    "delta_pct": 0.1,
    "reason": "promo expected",
    "emb": [0.1, 0.2, 0.3],  # length = base PARAMS["dims"] (3)
    "themes": ["HEART"],
}
