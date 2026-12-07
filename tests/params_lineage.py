"""EXPLAIN parameters for the WP5.3 queries (ADR-0022): explain/change_lineage ($eps; $sku,
$week, $c1, $c2 come from params_base), explain/driver_reads, eval/pair_driver_deltas
($c1, $c2), sim/change_alters, load/change_alters (rows: id, week, delta) and load/drivers
(rows gain read_anchor, read_from, read_to).

Merged with the other tests/params_*.py by tests/query_params.py (shared keys must agree).
"""

from __future__ import annotations

from typing import Any

PARAMS: dict[str, Any] = {
    "eps": 0.012,
    "rows": [
        {
            "week": "2011-W30",
            "read_anchor": "origin",
            "read_from": 0,
            "read_to": 0,
        }
    ],
}
