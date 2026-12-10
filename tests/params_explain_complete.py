"""EXPLAIN parameters for explain/pair_forecasts (explain completeness): $sku, $week, $c1, $c2,
the same values as params_base (merged by tests/query_params.py; shared keys must agree)."""

from __future__ import annotations

from typing import Any

PARAMS: dict[str, Any] = {"sku": "A", "week": "2011-W35", "c1": "2011-W30", "c2": "2011-W31"}
