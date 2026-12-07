"""EXPLAIN parameters for the explanation-evidence queries (ADR-0023): load/moved (rows: id,
forecast, effect) and sim/moved (no params).

Merged with the other tests/params_*.py by tests/query_params.py (shared keys must agree;
`rows` keys merge into one row).
"""

from __future__ import annotations

from typing import Any

PARAMS: dict[str, Any] = {
    "rows": [{"forecast": "85123A:2011-W31:2011-W32", "effect": 0.1}],
}
