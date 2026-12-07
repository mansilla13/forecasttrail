"""Golden outputs of the WP6 queries on the built store (queries/golden/analog_*.json).

The test (tests/test_analog.py, built-store goldens) and the writer share `compute_goldens`, so a
golden is always exactly what the test recomputes. Regenerate after a deliberate change with

    FT_STORE=stores/tmp/track-b uv run python -m tests.goldens_track_b

Floats are rounded to 6 decimals, dates are ISO strings, files end with a newline.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import relate

from forecasttrail.analog.method import GraphReader, Launch, find_analogs
from forecasttrail.config import get_config
from forecasttrail.graph import open_store, run_query

GOLDEN_DIR = get_config().paths.queries_dir / "golden"
LAUNCH = Launch("22957", date(2011, 1, 14), "test")  # test launch, week 2011-W02
CURVE_ANALOGS = ("35914", "22148")  # its top 2 day-0 analogs (w_theme 0.05, w_price 0.1)
DAY0_PARAMS = {"w_theme": 0.05, "w_price": 0.1, "k": 10}
WEEK1_PARAMS = {"k": 10}
COLD_START_COUNTS = "analog_cold_start_counts"


def _plain(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, list | tuple):
        return [_plain(x) for x in v]
    if hasattr(v, "item"):  # numpy scalar
        return _plain(v.item())
    return v


def _rows(df: pd.DataFrame) -> list[dict[str, Any]]:
    return [{k: _plain(v) for k, v in rec.items()} for rec in df.to_dict("records")]


def sku_checksum(skus: list[str]) -> str:
    return hashlib.sha256("\n".join(sorted(skus)).encode()).hexdigest()


def compute_goldens(conn: relate.Connection) -> dict[str, dict[str, Any]]:
    """name -> golden content (without the cold-start counts, which depend on the analogs step)."""
    reader = GraphReader(conn)
    lc = LAUNCH
    launch = {"sku": lc.sku, "launch": lc.launch.isoformat(), "launch_week": lc.launch_week}
    day0 = find_analogs(reader, lc, "day0", DAY0_PARAMS["k"], w_theme=DAY0_PARAMS["w_theme"],
                        w_price=DAY0_PARAMS["w_price"])  # fmt: skip
    week1 = find_analogs(reader, lc, "week1", WEEK1_PARAMS["k"])
    skus = [lc.sku, *CURVE_ANALOGS]
    curves = reader.df("analog/curves", {"skus": skus})
    products = reader.df("analog/products", {"skus": skus})
    eligible = reader.df("analog/eligible", {"launch": lc.launch})
    return {
        "analog_22957": {
            "launch": launch,
            "day0": {"params": DAY0_PARAMS, "rows": _rows(day0)},
            "week1": {"params": WEEK1_PARAMS, "rows": _rows(week1)},
        },
        "analog_curves_22957": {
            "launch": launch,
            "skus": skus,
            "curves": _rows(curves),
            "products": _rows(products),
        },
        "analog_eligible_22957": {
            "launch": launch,
            "n": len(eligible),
            "sku_sha256": sku_checksum(eligible["sku"].astype(str).tolist()),
        },
    }


def cold_start_counts(conn: relate.Connection) -> dict[str, int]:
    rows = run_query(conn, "analog/cold_start_counts")
    return {k: int(v or 0) for k, v in rows[0].items()} if rows else {}


def golden_path(name: str) -> Path:
    return GOLDEN_DIR / f"{name}.json"


def write_golden(name: str, content: dict[str, Any]) -> Path:
    path = golden_path(name)
    path.write_text(json.dumps(content, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def main() -> None:
    conn = open_store(get_config().paths.working_store, read_only=True)
    try:
        for name, content in compute_goldens(conn).items():
            print(f"wrote {write_golden(name, content)}")
        counts = cold_start_counts(conn)
        if counts.get("forecasts"):
            print(f"wrote {write_golden(COLD_START_COUNTS, counts)}")
        else:
            print("no cold-start forecasts in the store: count golden not written")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
