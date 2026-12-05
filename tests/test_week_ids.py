"""Week ids are zero-padded ISO week-year strings that sort chronologically (docs/plan.md §3).

Every query that compares week ids as strings (BOUGHT.first_week < $launch_week in analog/week1,
leakage rule L-a; Forecast.target_week; Change.cycle) depends on this.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from forecasttrail.analog.method import iso_week_id
from forecasttrail.config import get_config
from forecasttrail.ingest.clean import iso_week_label, iso_week_monday, week_start
from forecasttrail.ingest.pipeline import output_paths

ISO_ID = re.compile(r"^\d{4}-W\d{2}$")

# Year boundaries 2009/10, 2010/11, 2011/12 (2009 has an ISO week 53) plus mid-year dates.
SAMPLE = [
    date(2009, 12, 1),
    date(2009, 12, 27),
    date(2009, 12, 28),
    date(2009, 12, 31),
    date(2010, 1, 1),
    date(2010, 1, 3),
    date(2010, 1, 4),
    date(2010, 1, 10),
    date(2010, 3, 7),
    date(2010, 3, 8),
    date(2010, 7, 15),
    date(2010, 12, 26),
    date(2010, 12, 27),
    date(2010, 12, 31),
    date(2011, 1, 1),
    date(2011, 1, 2),
    date(2011, 1, 3),
    date(2011, 2, 6),
    date(2011, 2, 7),
    date(2011, 7, 18),
    date(2011, 9, 30),
    date(2011, 12, 25),
    date(2011, 12, 26),
    date(2011, 12, 31),
    date(2012, 1, 1),
    date(2012, 1, 2),
]


def _labels(dates: list[date]) -> list[str]:
    """Week ids exactly as the ingest code builds them (week_start, then iso_week_label)."""
    starts = week_start(pd.Series(pd.to_datetime(dates)), get_config().data.week_anchor)
    return [str(x) for x in iso_week_label(starts)]


def test_ingest_week_ids_are_zero_padded_iso_week_years() -> None:
    labels = _labels(SAMPLE)
    assert all(ISO_ID.match(x) for x in labels), labels
    got = dict(zip(SAMPLE, labels, strict=True))
    assert got[date(2010, 1, 1)] == "2009-W53"  # ISO week-year, not "2010-W53"
    assert got[date(2010, 1, 3)] == "2009-W53"
    assert got[date(2010, 1, 4)] == "2010-W01"
    assert got[date(2011, 1, 2)] == "2010-W52"
    assert got[date(2011, 2, 7)] == "2011-W06"
    assert got[date(2012, 1, 1)] == "2011-W52"
    assert got[date(2012, 1, 2)] == "2012-W01"
    assert got[date(2011, 1, 3)] == "2011-W01"
    assert _labels([date(2011, 2, 1)]) == ["2011-W05"]  # zero-padded


def test_week_ids_sort_like_dates_across_year_boundaries() -> None:
    labels = _labels(SAMPLE)
    by_date = [lab for _, lab in sorted(zip(SAMPLE, labels, strict=True))]
    assert sorted(labels) == by_date  # non-strict: same ISO week -> equal ids
    for (d1, l1), (d2, l2) in zip(
        zip(SAMPLE, labels, strict=True), zip(SAMPLE[1:], labels[1:], strict=True), strict=False
    ):
        assert (l1 < l2) == (d1 - timedelta(days=d1.weekday()) < d2 - timedelta(days=d2.weekday()))


@pytest.mark.parametrize("d", SAMPLE)
def test_week_ids_round_trip_through_iso_week_monday(d: date) -> None:
    (label,) = _labels([d])
    monday = iso_week_monday(label)
    assert isinstance(monday, datetime) and monday.weekday() == 0
    assert monday.date() <= d < monday.date() + timedelta(days=7)
    assert _labels([monday.date()]) == [label]
    assert iso_week_id(d) == label  # analog code builds launch_week the same way


def test_processed_week_ids_match_the_pattern() -> None:
    """The WP1 parquet (weekly_sales.week_iso, customer_product.first_week) if present."""
    paths = output_paths(get_config().paths.processed_dir)
    if not paths["weekly_sales"].is_file():
        pytest.skip("no processed data (run `ft data`)")
    ws = pd.read_parquet(paths["weekly_sales"], columns=["week_iso", "week_start"])
    cp = pd.read_parquet(paths["customer_product"], columns=["first_week"])
    for col in (ws["week_iso"], cp["first_week"]):
        assert col.astype(str).str.fullmatch(r"\d{4}-W\d{2}").all()
    weeks = ws.drop_duplicates("week_iso").sort_values("week_start")
    assert weeks["week_iso"].tolist() == sorted(weeks["week_iso"].tolist())
