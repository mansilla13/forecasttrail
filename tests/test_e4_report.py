"""E4 report section: the decomposition sentence claims a day-0 gain from the price penalty only
when w_theme = 0, k = k_vector, w_price > 0 and the vector_knn - analog WAPE CI excludes 0 in the
analog's favour (hand-made frames, no store)."""

from __future__ import annotations

from typing import Any

import pandas as pd

from forecasttrail.experiments.report import _e4

GAIN = "So the day-0 gain over vector-only kNN comes entirely from the price penalty"
DECOMP = "**Decomposition.**"


def _frame(w_price: float = 0.05, knn_lo: float = 0.02, knn_hi: float = 0.15) -> pd.DataFrame:
    tuned = {"tuned_on": "validation (10 launches)", "w_theme": 0.0, "w_price": w_price, "k": 20,
             "mix": 0.0, "k_week1": 10, "k_vector": 20, "shrink": 0.25}  # fmt: skip
    rows: list[dict[str, Any]] = []
    for mode, weeks in (("day0", "1-8"), ("week1", "2-8")):
        for method in ("analog", "theme_avg", "vector_knn"):
            row: dict[str, Any] = {
                "split": "test", "mode": mode, "method": method, "scored_weeks": weeks,
                "n_launches": 10, "wape": 1.0, "wape_lo": 0.9, "wape_hi": 1.1,
                "total_err": 0.8, "total_err_lo": 0.7, "total_err_hi": 0.9,
            }  # fmt: skip
            if method != "analog":
                row |= {"wape_minus_analog": 0.07, "wape_minus_analog_lo": -0.05,
                        "wape_minus_analog_hi": 0.05}  # fmt: skip
            if (mode, method) == ("day0", "vector_knn"):
                row |= {"wape_minus_analog_lo": knn_lo, "wape_minus_analog_hi": knn_hi}
            rows.append(row | tuned)
    return pd.DataFrame(rows)


def _text(df: pd.DataFrame) -> str:
    return "\n".join(_e4(df))


def test_e4_decomposition_gain_present_when_all_conditions_hold() -> None:
    text = _text(_frame())
    assert DECOMP in text and GAIN in text


def test_e4_decomposition_absent_when_w_price_zero() -> None:
    text = _text(_frame(w_price=0.0))
    assert DECOMP not in text and GAIN not in text


def test_e4_decomposition_no_gain_claim_when_ci_includes_zero() -> None:
    text = _text(_frame(knn_lo=-0.01, knn_hi=0.15))
    assert GAIN not in text
    assert DECOMP in text  # neutral, factual part only


def test_e4_decomposition_no_gain_claim_when_ci_favours_vector_knn() -> None:
    assert GAIN not in _text(_frame(knn_lo=-0.15, knn_hi=-0.02))


def test_e4_paired_table_from_committed_results() -> None:
    """The README's cold-start claims (paired CIs, weeks 2-8 WAPE, coverage) are in the report."""
    from forecasttrail.config import ROOT  # noqa: PLC0415

    df = pd.read_csv(ROOT / "eval" / "results" / "e4.csv")
    test = pd.DataFrame(df.loc[df["split"] == "test"])
    text = "\n".join(_e4(test))
    assert "WAPE minus analog" in text and "p10-p90 coverage (nominal 0.80)" in text
    analog_rows = [ln for ln in text.splitlines() if ln.startswith("| day0 | analog |")]
    assert len(analog_rows) == 2  # main table + paired table
    assert analog_rows[1].split("|")[4].strip() == "-"  # no difference against itself
