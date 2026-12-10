"""Golden outputs of the WP5 queries on the built track-A store (queries/golden/{explain,fva}_*.json).

Format (as queries/golden/sim_*.json): {query, params, total, rows}, floats rounded to 6 decimals,
files end with a newline. The test (tests/test_wp5.py) and this writer share CASES, so a golden
is exactly what the test recomputes. Regenerate after a deliberate change with

    FT_STORE=stores/tmp/track-a uv run python -m tests.goldens_wp5
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import relate

from forecasttrail.config import get_config
from forecasttrail.graph import open_store, run_query

GOLDEN_DIR = get_config().paths.queries_dir / "golden"

# name -> (query, params). Deterministic slices of the track-A store (simulation seed 7).
CASES: dict[str, tuple[str, dict[str, Any]]] = {
    "explain_history_22079_W36": ("explain/history", {"sku": "22079", "week": "2011-W36"}),
    # data_revision of 15056BL booked at 2011-W31 (found through rolling_12)
    "explain_change_revision_15056BL": (
        "explain/change",
        {"sku": "15056BL", "week": "2011-W32", "c1": "2011-W30", "c2": "2011-W31"},
    ),
    # price_change of 85123A booked at 2011-W32 (found through price)
    "explain_change_price_85123A": (
        "explain/change",
        {"sku": "85123A", "week": "2011-W33", "c1": "2011-W31", "c2": "2011-W32"},
    ),
    # model_bump at 2011-W35 (found through the base_value row)
    "explain_change_bump_22079": (
        "explain/change",
        {"sku": "22079", "week": "2011-W36", "c1": "2011-W34", "c2": "2011-W35"},
    ),
    # organic revision (no change booked for 20961 in the window): silent
    "explain_change_organic_20961": (
        "explain/change",
        {"sku": "20961", "week": "2011-W32", "c1": "2011-W30", "c2": "2011-W31"},
    ),
    # explain completeness: the owner's live MCP pairs (10 Dec), values + stored driver names
    "explain_pair_forecasts_21913": (
        "explain/pair_forecasts",
        {"sku": "21913", "week": "2011-W35", "c1": "2011-W33", "c2": "2011-W34"},
    ),
    "explain_pair_forecasts_22139": (
        "explain/pair_forecasts",
        {"sku": "22139", "week": "2011-W40", "c1": "2011-W36", "c2": "2011-W37"},
    ),
    "fva_by_planner": ("fva/by_planner", {}),
    # per-override errors behind the FVA CIs (fva_report), override id order
    "fva_override_errors": ("fva/override_errors", {}),
}


def _plain(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, list | tuple):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    return v


def compute(conn: relate.Connection, name: str) -> dict[str, Any]:
    query, params = CASES[name]
    rows = [{k: _plain(v) for k, v in r.items()} for r in run_query(conn, query, params)]
    return {"query": query, "params": params, "total": len(rows), "rows": rows}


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
