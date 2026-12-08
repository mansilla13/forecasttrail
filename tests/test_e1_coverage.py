"""WP9: measured p10-p90 coverage of the cycle forecasts on the E1 backtest (pure parts, report
line, and a golden of eval/forecast_intervals on the built store).

Regenerate the golden after a deliberate change with

    FT_STORE=<built store> uv run python -m tests.test_e1_coverage
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
import relate

from forecasttrail.config import get_config
from forecasttrail.experiments.e1 import coverage_columns, interval_coverage, interval_rows
from forecasttrail.experiments.report import _e1_coverage
from forecasttrail.experiments.stats import resample_counts
from forecasttrail.graph import open_store, run_query

CFG = get_config()
GOLDEN = CFG.paths.queries_dir / "golden" / "eval_forecast_intervals.json"
GOLDEN_LIMIT = 5


def _rows() -> pd.DataFrame:
    """SKU a: 3 of 4 covered (two on a bound); SKU b: 1 of 4 covered -> 4 / 8 = 0.5."""
    return pd.DataFrame(
        {
            "sku": ["a"] * 4 + ["b"] * 4,
            "horizon": [1, 2, 1, 2] * 2,
            "p10": [0.0, 2.0, 1.0, 1.0, 5.0, 5.0, 5.0, 0.0],
            "p90": [4.0, 6.0, 3.0, 3.0, 9.0, 9.0, 9.0, 0.0],
            "actual": [0.0, 6.0, 2.0, 4.0, 1.0, 10.0, 4.9, 0.0],
        }
    )


def test_interval_coverage_known_share_and_bounds_count() -> None:
    counts = resample_counts(2, 500, 0)
    ci = interval_coverage(_rows(), ["a", "b"], counts, 0.95)
    assert ci.value == pytest.approx(0.5)
    assert ci.lo <= ci.value <= ci.hi
    assert ci.lo == pytest.approx(0.25) and ci.hi == pytest.approx(0.75)  # all b / all a


def test_interval_coverage_boundary_equality_is_covered() -> None:
    eq = pd.DataFrame({"sku": ["a", "a"], "p10": [2.0, 0.0], "p90": [5.0, 0.0],
                       "actual": [2.0, 0.0]})  # fmt: skip
    ci = interval_coverage(eq, ["a"], resample_counts(1, 10, 0), 0.95)
    assert (ci.value, ci.lo, ci.hi) == (1.0, 1.0, 1.0)


def test_interval_coverage_is_seeded() -> None:
    a = interval_coverage(_rows(), ["a", "b"], resample_counts(2, 200, 7), 0.95)
    b = interval_coverage(_rows(), ["a", "b"], resample_counts(2, 200, 7), 0.95)
    assert a == b


def test_coverage_columns_fill_deployed_rows_only() -> None:
    table = pd.DataFrame({"method": ["lightgbm", "deployed", "deployed", "deployed"],
                          "horizon": ["all", "all", "1", "2"]})  # fmt: skip
    out = coverage_columns(table, _rows(), ["a", "b"], CFG.eval)
    cov = out.set_index(["method", "horizon"])["p10_p90_coverage"]
    assert np.isnan(cov[("lightgbm", "all")])
    assert cov[("deployed", "all")] == pytest.approx(0.5)
    assert cov[("deployed", "1")] == pytest.approx(0.5)  # a: 2/2, b: 0/2
    assert cov[("deployed", "2")] == pytest.approx(0.5)  # a: 1/2, b: 1/2


def test_interval_rows_types() -> None:
    df = interval_rows([{"sku": 22139, "cycle": "2011-W30", "horizon": 1,
                         "target_week": "2011-W31", "p10": 1, "p90": 3}])  # fmt: skip
    assert list(df.columns) == ["sku", "cycle", "horizon", "p10", "p90"]
    assert df.loc[0, "sku"] == "22139" and df["p90"].dtype == float


def test_report_coverage_line() -> None:
    df = pd.DataFrame(
        [
            {"method": "deployed", "horizon": h, "p10_p90_coverage": v,
             "p10_p90_coverage_lo": v - 0.01, "p10_p90_coverage_hi": v + 0.01,
             "p10_p90_nominal": 0.8, "ci_level": 0.95}
            for h, v in (("all", 0.8123), ("1", 0.8))
        ]
        + [{"method": "lightgbm", "horizon": "all", "p10_p90_coverage": np.nan}]
    )  # fmt: skip
    text = "\n".join(_e1_coverage(df))
    assert "p10-p90 coverage (nominal 0.80): 0.812 [0.802, 0.822]" in text
    assert "horizon 1: 0.800 [0.790, 0.810]" in text
    assert _e1_coverage(df.drop(columns="p10_p90_coverage")) == []


# ---------------------------------------------------------------- golden (built store)


def compute(conn: relate.Connection) -> dict[str, Any]:
    rows = run_query(conn, "eval/forecast_intervals")
    return {"query": "eval/forecast_intervals", "params": {}, "limit": GOLDEN_LIMIT,
            "total": len(rows), "rows": rows[:GOLDEN_LIMIT]}  # fmt: skip


def test_built_store_forecast_intervals_golden(built_store: relate.Connection) -> None:
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    got = compute(built_store)
    if got["total"] == 0:
        pytest.skip("no cycle forecasts in the built store (run `ft build --step cycles`)")
    assert got["total"] == golden["total"]
    want = [{k: pytest.approx(v, rel=1e-9) if isinstance(v, float) else v for k, v in r.items()}
            for r in golden["rows"]]  # fmt: skip
    assert got["rows"] == want


def test_forecast_intervals_golden_ends_with_a_newline() -> None:
    assert GOLDEN.read_text(encoding="utf-8").endswith("}\n")


def write_golden(path: Path) -> None:
    conn = open_store(path, read_only=True)
    try:
        content = compute(conn)
    finally:
        conn.close()
    GOLDEN.write_text(json.dumps(content, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    write_golden(CFG.paths.working_store)
