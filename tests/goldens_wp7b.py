"""Golden outputs of the WP7b agent queries on the built full store (queries/golden/agent_*.json).

Format as tests/goldens_wp5.py: {query, params, total, rows}; floats rounded to 6 decimals,
dates as ISO strings. The test (tests/test_wp7b_goldens.py) and this writer share CASES.
Regenerate after a deliberate change with

    FT_STORE=stores/tmp/wp7b uv run python -m tests.goldens_wp7b

Not covered here: agent/analogs_by_text (needs an embedding), agent/record_override and
agent/writers_progress (writes; tested on the fixture and in the @cli two-writer tests),
agent/latest_forecasts (1,200 rows; tested on the fixture).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import relate

from forecasttrail.config import get_config
from forecasttrail.graph import open_store, run_query

GOLDEN_DIR = get_config().paths.queries_dir / "golden"
_SCOPE = get_config().scope


def _d(iso: str) -> date:
    return date.fromisoformat(iso)


CASES: dict[str, tuple[str, dict[str, Any]]] = {
    "agent_scope_summary": ("agent/scope_summary", {}),
    "agent_scope_skus_page1": ("agent/scope_skus", {"offset": 0, "limit": 5}),
    "agent_scope_skus_last": ("agent/scope_skus", {"offset": 298, "limit": 5}),
    "agent_scope_launches_validation": (
        "agent/scope_launches",
        {
            "from": _d(_SCOPE.validation_launch_from),
            "to": _d(_SCOPE.validation_launch_to),
            "offset": 0,
            "limit": 5,
        },
    ),
    "agent_scope_launches_test": (
        "agent/scope_launches",
        {
            "from": _d(_SCOPE.test_launch_from),
            "to": _d(_SCOPE.test_launch_to),
            "offset": 0,
            "limit": 5,
        },
    ),
    "agent_sku_scope_22139": ("agent/sku_scope", {"sku": "22139"}),
    "agent_sku_scope_23167": ("agent/sku_scope", {"sku": "23167"}),
    "agent_sku_scope_unknown": ("agent/sku_scope", {"sku": "99999"}),
    "agent_list_cycles": ("agent/list_cycles", {}),
    "agent_product_22139": ("agent/product", {"sku": "22139"}),
    "agent_planner_christmas_booster": ("agent/planner", {"planner": "christmas_booster"}),
    "agent_cold_start_23167": ("agent/cold_start", {"sku": "23167"}),
    "agent_check_forecast_ids": ("agent/check_forecast_ids", {}),
    "agent_check_in_cycle": ("agent/check_in_cycle", {}),
    "agent_check_cold_start": ("agent/check_cold_start", {}),
    "agent_check_overrides": ("agent/check_overrides", {}),
    "agent_check_cycle_2011_W41": ("agent/check_cycle", {"cycle": "2011-W41"}),
}


def _plain(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, list | tuple):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    return v


def compute(conn: relate.Connection, name: str) -> dict[str, Any]:
    query, params = CASES[name]
    rows = [{k: _plain(v) for k, v in r.items()} for r in run_query(conn, query, params)]
    return {"query": query, "params": _plain(params), "total": len(rows), "rows": rows}


def golden_path(name: str) -> Path:
    return GOLDEN_DIR / f"{name}.json"


def main() -> None:
    conn = open_store(get_config().paths.working_store, read_only=True)
    try:
        for name in CASES:
            path = golden_path(name)
            path.write_text(
                json.dumps(compute(conn, name), indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            print(f"wrote {path}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
