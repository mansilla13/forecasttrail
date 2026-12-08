"""Golden outputs of the WP5.3 queries (ADR-0022) on the built store
(queries/golden/lineage_*.json).

Format as tests/goldens_wp5.py: {query, params, total, rows}, floats rounded to 6 decimals. The
test (tests/test_lineage.py) and this writer share CASES. Regenerate after a deliberate change:

    FT_STORE=stores/tmp/lineage uv run python -m tests.goldens_lineage
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import relate

from forecasttrail.config import get_config
from forecasttrail.graph import open_store, run_query

GOLDEN_DIR = get_config().paths.queries_dir / "golden"
EPS = get_config().explain.lineage_epsilon

# name -> (query, params). The explain/change golden pairs of tests/goldens_wp5.py, week-level.
CASES: dict[str, tuple[str, dict[str, Any]]] = {
    # data_revision of 15056BL booked at 2011-W31 (revised W28..W30; rolling_12 reads them)
    "lineage_change_revision_15056BL": (
        "explain/change_lineage",
        {"sku": "15056BL", "week": "2011-W32", "c1": "2011-W30", "c2": "2011-W31", "eps": EPS},
    ),
    # price_change of 85123A booked at 2011-W32 (price reads L = 2011-W31)
    "lineage_change_price_85123A": (
        "explain/change_lineage",
        {"sku": "85123A", "week": "2011-W33", "c1": "2011-W31", "c2": "2011-W32", "eps": EPS},
    ),
    # model_bump at 2011-W35 (base_value row, unchanged)
    "lineage_change_bump_22079": (
        "explain/change_lineage",
        {"sku": "22079", "week": "2011-W36", "c1": "2011-W34", "c2": "2011-W35", "eps": EPS},
    ),
    # organic revision: silent
    "lineage_change_organic_20961": (
        "explain/change_lineage",
        {"sku": "20961", "week": "2011-W32", "c1": "2011-W30", "c2": "2011-W31", "eps": EPS},
    ),
    "lineage_driver_reads": ("explain/driver_reads", {}),
    # explain_change's reads_changed_weeks input: the 15056BL revision's ALTERS weeks, horizon 1
    "lineage_change_alters_15056BL": (
        "explain/change_alters",
        {"sku": "15056BL", "week": "2011-W32", "c1": "2011-W30", "c2": "2011-W31"},
    ),
    "lineage_change_alters": ("sim/change_alters", {}),
    "lineage_pair_driver_deltas_W30_W31": (
        "eval/pair_driver_deltas",
        {"c1": "2011-W30", "c2": "2011-W31"},
    ),
}


# name -> SKUs whose rows the golden keeps (the query has no SKU filter; its full output is a few
# hundred KB). The SKUs of the explain/change_lineage cases above.
GOLDEN_SKUS: dict[str, tuple[str, ...]] = {
    "lineage_pair_driver_deltas_W30_W31": ("15056BL", "20961", "22079", "85123A"),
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
    out: dict[str, Any] = {"query": query, "params": params, "total": len(rows)}
    skus = GOLDEN_SKUS.get(name)
    if skus is not None:
        rows = [r for r in rows if r.get("sku") in skus]
        out["skus"] = list(skus)
    return {**out, "rows": rows}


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
