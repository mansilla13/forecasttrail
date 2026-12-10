"""Explain completeness: the factors explain_change returns multiply to the forecast ratio.

explain/change keeps its top 3 drivers (horizon excluded) and base_value (E3a reads it
unchanged); forecasttrail.explain.complete_rows adds one "remaining stored drivers: <names>
(combined)" row, factor = (v2 / v1) / product of the other factors.

Tolerance: relative 1e-9 on the raw floats (the stored decomposition is exact to ~1e-14:
log(value) = Cycle.base_value + sum of stored DRIVEN_BY.shap). The viewer shows factors to 2
decimals (round half away from zero) and forecast values to 1 decimal, so its check is an
interval: the product of the displayed factors, each +-0.005, must contain the ratio of the
displayed values (each +-0.05).
"""

from __future__ import annotations

import itertools
import json
import math

import pytest
import relate

from forecasttrail.config import get_config
from forecasttrail.explain import complete_rows, is_remaining, remaining_label, remaining_row
from forecasttrail.fmt import round_half_away
from forecasttrail.graph import run_query

REL = 1e-9

# ------------------------------------------------------------------ unit (known numbers)


def test_remaining_row_completes_the_ratio() -> None:
    rows = [
        {"driver": "price", "factor": 1.25, "source": "price_list", "changes": [],
         "overrides": ["Olivia: promo expected"]},
        {"driver": "OTHER", "factor": 0.8, "source": None, "changes": [], "overrides": []},
        {"driver": "base_value", "factor": 1.0, "source": "model", "changes": [],
         "overrides": []},
    ]  # fmt: skip
    row = remaining_row(rows, 10.0, 15.0, ["rolling_12", "price", "OTHER", "horizon", "lag_52"])
    # 15 / 10 = 1.5; 1.25 * 0.8 * 1.0 = 1.0, so the rest is x1.5
    assert row["factor"] == pytest.approx(1.5, rel=REL)
    assert row["combines"] == ["horizon", "lag_52", "rolling_12"]
    assert row["driver"] == "remaining stored drivers: horizon, lag_52, rolling_12 (combined)"
    assert row["source"] is None and row["changes"] == []
    assert row["overrides"] == ["Olivia: promo expected"]
    assert math.prod(r["factor"] for r in [*rows, row]) == pytest.approx(1.5, rel=REL)


def test_remaining_label_is_never_other() -> None:
    assert remaining_label([]) == "remaining stored drivers: none (combined)"
    assert is_remaining(remaining_label(["lag_52"]))
    for name in ("OTHER", "base_value", "horizon", "rolling_12"):
        assert not is_remaining(name)


def test_complete_rows_on_the_fixture(ro_fixture: relate.Connection) -> None:
    params = {"sku": "85123A", "week": "2011-W32", "c1": "2011-W30", "c2": "2011-W31"}
    rows = complete_rows(ro_fixture, run_query(ro_fixture, "explain/change", params), params)
    pair = {r["cycle"]: r["value"] for r in run_query(ro_fixture, "explain/pair_forecasts", params)}
    assert is_remaining(rows[-1]["driver"]) and not any(
        is_remaining(r["driver"]) for r in rows[:-1]
    )
    ratio = pair["2011-W31"] / pair["2011-W30"]
    assert math.prod(r["factor"] for r in rows) == pytest.approx(ratio, rel=REL)


def test_complete_rows_adds_nothing_without_rows(ro_fixture: relate.Connection) -> None:
    params = {"sku": "85123A", "week": "2011-W32", "c1": "2011-W30", "c2": "2011-W31"}
    assert complete_rows(ro_fixture, [], params) == []


# ------------------------------------------------------------------ viewer (committed JSON)


def _paths() -> list[dict]:
    path = get_config().paths.viewer_data / "paths.json"
    return json.loads(path.read_text(encoding="utf-8"))["paths"]


def test_viewer_paths_multiply_to_the_ratio() -> None:
    """Every exported SKU path: one remaining row, last-ranked data; the exported factors give
    the exported value ratio (4-decimal floats: rel 1e-3), and the displayed list (2 decimals)
    contains the ratio of the displayed values (1 decimal) within display rounding."""
    for p in _paths():
        values = {
            e["data"]["cycle"]: e["data"]["value"]
            for e in p["elements"]["nodes"]
            if e["data"]["kind"] == "Forecast"
        }
        v1, v2 = values[p["c1"]], values[p["c2"]]
        rest = [r for r in p["explanation"] if is_remaining(r["driver"])]
        assert len(rest) == 1, p["sku"]
        assert rest[0]["driver"] == remaining_label(rest[0]["combines"])
        prod = math.prod(r["factor"] for r in p["explanation"])
        assert prod == pytest.approx(v2 / v1, rel=1e-3), p["sku"]
        shown = [round_half_away(r["factor"], 2) for r in p["explanation"]]
        lo = math.prod(f - 0.005 for f in shown)
        hi = math.prod(f + 0.005 for f in shown)
        d1, d2 = round_half_away(v1, 1), round_half_away(v2, 1)
        assert lo <= (d2 + 0.05) / (d1 - 0.05) and (d2 - 0.05) / (d1 + 0.05) <= hi, p["sku"]


# ------------------------------------------------------------------ built store


def _check_pair(conn: relate.Connection, params: dict[str, str]) -> list[dict]:
    rows = complete_rows(conn, run_query(conn, "explain/change", params), params)
    pair = {r["cycle"]: r["value"] for r in run_query(conn, "explain/pair_forecasts", params)}
    ratio = pair[params["c2"]] / pair[params["c1"]]
    assert is_remaining(rows[-1]["driver"]), params
    assert math.prod(r["factor"] for r in rows) == pytest.approx(ratio, rel=REL), params
    return rows


@pytest.mark.parametrize(
    ("sku", "week", "c1", "c2", "combines"),
    [
        ("21913", "2011-W35", "2011-W33", "2011-W34",
         ["lag_2", "lag_52", "rolling_12", "week_of_year"]),
        ("22139", "2011-W40", "2011-W36", "2011-W37",
         ["christmas_season", "lag_52", "rolling_12", "week_of_year"]),
    ],
)  # fmt: skip
def test_owner_pairs_multiply_to_the_ratio(  # noqa: PLR0917
    built_store: relate.Connection, sku: str, week: str, c1: str, c2: str, combines: list[str]
) -> None:
    """The owner's live MCP pairs (10 Dec): the top-3 + base_value product was 1.72 vs 1.66
    (21913) and 1.78 vs 1.94 (22139); with the remaining row it is the ratio."""
    if not run_query(built_store, "agent/list_cycles"):
        pytest.skip("the built store has no cycles")
    rows = _check_pair(built_store, {"sku": sku, "week": week, "c1": c1, "c2": c2})
    assert rows[-1]["combines"] == combines


@pytest.mark.slow
def test_every_store_pair_multiplies_to_the_ratio(built_store: relate.Connection) -> None:
    """Every consecutive-cycle pair returned by eval/pair_driver_deltas (9,900 on the full build,
    ~90 s): the pairs where a stored driver has a read window, i.e. the pairs E3a scores."""
    cycles = [r["cycle"] for r in run_query(built_store, "agent/list_cycles")]
    if len(cycles) < 2:
        pytest.skip("the built store has fewer than two cycles")
    pairs = {
        (r["sku"], r["week"], c1, c2)
        for c1, c2 in itertools.pairwise(cycles)
        for r in run_query(built_store, "eval/pair_driver_deltas", {"c1": c1, "c2": c2})
    }
    assert pairs
    for sku, week, c1, c2 in sorted(pairs):
        _check_pair(built_store, {"sku": sku, "week": week, "c1": c1, "c2": c2})
