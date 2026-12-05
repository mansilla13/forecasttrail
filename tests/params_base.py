"""EXPLAIN parameters for queries/load/*, analog/*, explain/*, fva/*, features/* (WP0-WP2, SEAM).

Merged with every other tests/params_*.py by tests/query_params.py; add a new params_<track>.py
module instead of editing this one.
"""

from __future__ import annotations

from datetime import date
from typing import Any

# Dummy values for every parameter used in queries/*.cypher (EXPLAIN only plans, never runs).
PARAMS: dict[str, Any] = {
    "sku": "A",
    "week": "2011-W35",
    "c1": "2011-W30",
    "c2": "2011-W31",
    "new": "A",
    "launch": date(2011, 3, 1),
    "launch_week": "2011-W09",
    "launch_week_plus_1": "2011-W10",
    "w_theme": 0.05,
    "w_price": 0.1,
    "k": 10,
    "from": date(2011, 1, 1),
    "as_of": date(2011, 2, 1),
    "dims": 3,
    # one row carrying every key used by queries/load/*.cypher
    "rows": [
        {
            "sku": "A",
            "description": "WHITE HEART",
            "price_band": 1,
            "launch_price": 1.0,
            "first_sale": date(2011, 1, 3),
            "curve_complete": date(2011, 2, 28),
            "is_launch": False,
            "emb": [0.1, 0.2, 0.3],
            "name": "HEART",
            "keywords": ["HEART"],
            "theme": "HEART",
            "iso": "2011-W01",
            "start": date(2011, 1, 3),
            "id": "12346",
            "country": "United Kingdom",
            "week_iso": "2011-W01",
            "qty": 1,
            "revenue": 1.0,
            "price": 1.0,
            "customer_id": "12346",
            "first_week": "2011-W01",
            "n_orders": 1,
        }
    ],
}
