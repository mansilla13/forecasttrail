"""Golden outputs of the WP8 export queries (queries/export/*) on the built store
(queries/golden/export_*.json).

The test (tests/test_export.py) and the writer share `compute_goldens`, so a golden is exactly
what the test recomputes. Regenerate after a deliberate change with

    FT_STORE=stores/tmp/track-d uv run python -m tests.goldens_track_d

Floats are rounded to 6 decimals, dates are ISO strings, lists from collect() are sorted, files
end with a newline. The path queries run on the top demo candidate.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import relate

from forecasttrail.config import get_config
from forecasttrail.graph import open_store, run_query
from forecasttrail.graph.viewer_json import plain

GOLDEN_DIR = get_config().paths.queries_dir / "golden"
LIMIT = 3
DIGITS = 6


def _rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        out.append({k: sorted(v, key=str) if isinstance(v, list) else v for k, v in row.items()})
    return plain(out, DIGITS)


def compute_goldens(conn: relate.Connection) -> dict[str, Any]:
    """Golden file stem -> content."""
    demo = _rows(run_query(conn, "export/demo_candidates", {"limit": LIMIT}))
    top = demo[0]
    sw = {"sku": top["sku"], "week": top["week"]}
    window = {"sku": top["sku"], "c1": top["c1"], "c2": top["c2"]}
    forecasts = _rows(run_query(conn, "export/path_forecasts", sw))
    return {
        "export_demo_candidates": {"params": {"limit": LIMIT}, "rows": demo},
        "export_path": {
            "params": {**sw, "c1": top["c1"], "c2": top["c2"]},
            "path_forecasts": forecasts,
            "path_drivers": _rows(run_query(conn, "export/path_drivers", sw)),
            "path_changes": _rows(run_query(conn, "export/path_changes", window)),
            "path_overrides": _rows(run_query(conn, "export/path_overrides", sw)),
            "actuals": _rows(
                run_query(conn, "export/actuals", {"sku": top["sku"], "week_ids": [top["week"]]})
            ),
        },
        "export_cold_start_candidates": {
            "params": {"limit": LIMIT},
            "rows": _rows(run_query(conn, "export/cold_start_candidates", {"limit": LIMIT})),
        },
    }


def golden_path(name: str) -> Path:
    return GOLDEN_DIR / f"{name}.json"


def dump(content: Any) -> str:
    return json.dumps(content, indent=1, sort_keys=True) + "\n"


def main() -> None:
    store = get_config().paths.working_store
    conn = open_store(store, read_only=True)
    try:
        goldens = compute_goldens(conn)
    finally:
        conn.close()
    for name, content in goldens.items():
        golden_path(name).write_text(dump(content), encoding="utf-8")
        print(f"wrote {golden_path(name)}")


if __name__ == "__main__":
    main()
