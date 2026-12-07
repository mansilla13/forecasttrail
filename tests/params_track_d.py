"""EXPLAIN parameters for the Track D (WP8) queries: queries/export/*. Merged with the other
tests/params_*.py by tests/query_params.py ($sku, $week, $c1, $c2 come from params_base)."""

from __future__ import annotations

from typing import Any

PARAMS: dict[str, Any] = {
    "limit": 3,
    "week_ids": ["2011-W35", "2011-W36"],  # export/actuals; "weeks" is an int in params_track_a
    "owner": "SOLD",  # export/drop_node_property, export/drop_rel_property
    "key": "revenue",
}
