"""EXPLAIN parameters for the Track B (WP6) queries: analog/*, load/analog/cold_start_forecasts,
load/analog/based_on. Merged with the other tests/params_*.py by tests/query_params.py."""

from __future__ import annotations

from typing import Any

# analog/week1's $launch_week must be an ISO week id string ("2011-W09": BOUGHT.first_week is a
# string). tests/params_base.py (not editable from a track) still passes the int 70 for EXPLAIN;
# a different value here would make tests/query_params.py raise, so the string type is pinned by
# tests/test_analog.py (test_week1_launch_week_is_an_iso_string) instead.
PARAMS: dict[str, Any] = {
    "skus": ["A", "B"],
    # keys of load/cold_start_forecasts and load/based_on rows not already in params_base
    "rows": [
        {
            "cycle": "2011-W09",
            "target_week": "2011-W10",
            "horizon": 2,
            "value": 3.0,
            "p10": 1.0,
            "p90": 6.0,
            "analog": "B",
            "weight": 0.5,
            "method": "day0",
            "rank": 1,
        }
    ],
}
