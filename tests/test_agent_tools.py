"""WP7a: agent tools on the fixture store (tests/fixtures/trail.py), values hand-checked."""

from __future__ import annotations

import inspect
import math
import re
from collections.abc import Callable
from datetime import date

import numpy as np
import pandas as pd
import pytest
import relate

from forecasttrail.agent import tools
from forecasttrail.agent.agents import PLANNER_INSTRUCTIONS
from forecasttrail.agent.tools import ToolEnv, ToolError, call_tool
from forecasttrail.graph import RetryStats, run_query
from tests.fixtures.trail import CYCLES, TOP5


def test_list_cycles(ro_fixture: relate.Connection) -> None:
    out = tools.list_cycles(ro_fixture)
    assert [c.cycle for c in out.cycles] == ["2011-W30", "2011-W31"]
    assert out.latest == "2011-W31"
    assert out.cycles[0].as_of == date(2011, 7, 24)  # Sunday before the cycle week
    assert out.cycles[0].model_version == "fixture-1"


def test_forecast_history_newest_first(ro_fixture: relate.Connection) -> None:
    out = tools.forecast_history(ro_fixture, "85123A", "2011-W32")
    assert out.for_target_week == "2011-W32"
    assert [(p.made_in_cycle, p.horizon_weeks) for p in out.points] == [
        ("2011-W31", 1),
        ("2011-W30", 2),
    ]
    assert out.meaning.startswith("Each row is the forecast for target week 2011-W32 as produced")
    w31 = math.exp(CYCLES["2011-W31"] + sum(TOP5[("85123A", "2011-W31")].values()) + 0.02)
    assert out.points[0].value == pytest.approx(w31, rel=1e-6)
    assert out.points[0].p10 < out.points[0].value < out.points[0].p90  # type: ignore[operator]


def test_interval_is_called_a_prediction_interval(ro_fixture: relate.Connection) -> None:
    """p10-p90 is a prediction interval for actual sales; 'confidence interval' only negated."""
    glossary = PLANNER_INSTRUCTIONS.split("Glossary:")[1].split("Answer only")[0]
    meaning = tools.forecast_history(ro_fixture, "85123A", "2011-W32").meaning
    for text in (glossary, meaning):
        assert "prediction interval" in text and "confidence interval" not in text.replace(
            "not a confidence interval", ""
        )


def test_forecast_history_unknown_sku_names_the_scope(ro_fixture: relate.Connection) -> None:
    with pytest.raises(tools.ScopeError, match=r"not a known product.*list_scope"):
        tools.forecast_history(ro_fixture, "NOPE", "2011-W32")


def test_explain_change_top_driver_is_the_price_change(ro_fixture: relate.Connection) -> None:
    out = tools.explain_change(ro_fixture, "85123A", "2011-W32", "2011-W30", "2011-W31")
    assert (out.for_target_week, out.from_cycle, out.to_cycle) == (
        "2011-W32",
        "2011-W30",
        "2011-W31",
    )
    assert "target week 2011-W32" in out.meaning and "cycle 2011-W30" in out.meaning
    assert not {"target_week", "cycle_from", "cycle_to"} & set(out.model_dump())
    # top 3 drivers (horizon excluded) + the base_value row (model; ADR-0016), then the
    # remaining stored drivers combined: together the factors give the forecast ratio
    rest = "remaining stored drivers: OTHER, theme_momentum, week_of_year (combined)"
    assert [d.driver for d in out.drivers] == ["price", "lag_1", "rolling_4", "base_value", rest]
    assert out.drivers[4].combines == ["OTHER", "theme_momentum", "week_of_year"]
    assert out.drivers[4].source is None
    assert all(not d.combines for d in out.drivers[:4])
    values = {p.made_in_cycle: p.value
              for p in tools.forecast_history(ro_fixture, "85123A", "2011-W32").points}  # fmt: skip
    ratio = values["2011-W31"] / values["2011-W30"]
    assert math.prod(d.factor for d in out.drivers) == pytest.approx(ratio, rel=1e-9)
    assert out.drivers[3].source == "model"
    price = out.drivers[0]
    assert price.factor == pytest.approx(math.exp(-0.45))
    assert price.source == "price_list"
    assert price.overrides == ["Olivia: promo expected"]
    # grouped by change: the price change once, reached via the price driver only
    assert [c.description for c in out.changes] == ["Simulated: list price of 85123A raised 10%"]
    assert [r.driver for r in out.changes[0].reached_via] == ["price"]
    assert "changes lists each logged change once" in out.meaning
    # owner rule: the ratio first, then its text; the stored effect is never returned
    assert (
        "effect_ratio = value \u00f7 value without the change (\u00d71.37 means the forecast "
        "is 37.1% higher than without the change)"
    ) in out.meaning
    c = out.changes[0].model_dump()
    assert list(c)[:3] == ["effect_ratio", "vs_without_change", "description"]
    assert "effect" not in c and "effect" not in str(list(out.model_dump()))
    raw = run_query(
        ro_fixture,
        "explain/change",
        {"sku": "85123A", "week": "2011-W32", "c1": "2011-W30", "c2": "2011-W31"},
    )
    (stored,) = [i["effect"] for r in raw for i in r["changes"] if i]  # fmt: skip
    assert c["effect_ratio"] == pytest.approx(1 / (1 - stored))
    assert c["vs_without_change"] == f"{(1 / (1 - stored) - 1) * 100:+.1f}% vs. without the change"


def test_effect_is_never_presented_as_a_percent(ro_fixture: relate.Connection) -> None:
    """Owner rule: the glossary, the explain_change docstrings and the meaning line describe
    effect_ratio only; the raw word `effect` (value - value_cf) / value never appears there."""
    from forecasttrail import mcp_server  # noqa: PLC0415
    from forecasttrail.agent import agents  # noqa: PLC0415

    out = tools.explain_change(ro_fixture, "85123A", "2011-W32", "2011-W30", "2011-W31")
    mcp_doc = inspect.getsource(mcp_server)
    mcp_doc = mcp_doc[
        mcp_doc.index("async def explain_change") : mcp_doc.index("return await call(")
    ]
    for text in (out.meaning, agents.PLANNER_INSTRUCTIONS, agents.explain_change.__doc__ or "",
                 mcp_doc):  # fmt: skip
        assert not re.search(r"\beffect\b(?!_ratio|_cycle)\s*[=:(]", text), text
        assert "+27%" not in text


@pytest.mark.parametrize(
    ("group_by", "groups"),
    [("planner", ["Olivia", "Sam"]), ("reason", ["promo expected", "stock risk"])],
)
def test_fva_report_groups(ro_fixture: relate.Connection, group_by: str, groups: list[str]) -> None:
    out = tools.fva_report(ro_fixture, group_by)  # type: ignore[arg-type]
    assert sorted(r.group for r in out.rows) == groups
    assert sum(r.n for r in out.rows) == 3
    for r in out.rows:
        assert r.fva == pytest.approx(r.mae_model - r.mae_final)
    assert [r.fva for r in out.rows] == sorted(r.fva for r in out.rows)
    for r in out.rows:  # every row carries its bootstrap CI and the verdict read from it
        assert r.fva_lo is not None and r.fva_hi is not None
        assert r.fva_lo <= r.fva + 1e-9 and r.fva - 1e-9 <= r.fva_hi
        assert r.verdict == tools.fva_verdict(r.fva_lo, r.fva_hi)
    assert "did not help (CI includes 0)" in out.meaning
    assert "informed_planner reads realized actuals, so its gain is by construction" in out.meaning


@pytest.mark.parametrize(
    ("lo", "hi", "verdict"),
    [
        (0.5, 3.0, "helped"),
        (-3.0, -0.5, "hurt"),
        (-11.83, 0.91, "did not help (CI includes 0)"),
        (-1.0, 2.0, "did not help (CI includes 0)"),
        (0.0, 2.0, "did not help (CI includes 0)"),  # lo must be > 0 to say helped
        (-2.0, 0.0, "did not help (CI includes 0)"),  # hi must be < 0 to say hurt
    ],
)
def test_fva_verdict_rule(lo: float, hi: float, verdict: str) -> None:
    assert tools.fva_verdict(lo, hi) == verdict


def test_with_fva_cis_checks_the_per_override_errors() -> None:
    rows = tools.regroup_fva(
        [{"planner": "A", "reason": "x", "n": 2, "mae_model": 3.0, "mae_final": 1.0, "fva": 2.0}],
        "planner",
    )
    ev = tools.get_config().eval
    ok = pd.DataFrame(
        {
            "planner": ["A", "A"],
            "reason": ["x", "x"],
            "err_model": [2.0, 4.0],
            "err_final": [1.0, 1.0],
        }
    )
    (row,) = tools.with_fva_cis(rows, ok, "planner", ev)
    assert row.fva_lo is not None and row.fva_hi is not None
    assert 1.0 <= row.fva_lo <= row.fva_hi <= 3.0 and row.verdict == "helped"
    with pytest.raises(RuntimeError, match="do not reproduce"):
        tools.with_fva_cis(rows, ok.iloc[:1], "planner", ev)


def test_regroup_fva_is_n_weighted() -> None:
    rows = [
        {"planner": "A", "reason": "x", "n": 1, "mae_model": 2.0, "mae_final": 1.0, "fva": 1.0},
        {"planner": "A", "reason": "y", "n": 3, "mae_model": 4.0, "mae_final": 5.0, "fva": -1.0},
    ]
    (a,) = tools.regroup_fva(rows, "planner")
    assert (a.n, a.mae_model, a.mae_final) == (4, 3.5, 4.0)
    assert a.fva == pytest.approx(-0.5)


def test_explain_change_rejects_reversed_cycles(ro_fixture: relate.Connection) -> None:
    with pytest.raises(ToolError, match=r"cycle_from \(2011-W31\) must be earlier than cycle_to"):
        tools.explain_change(ro_fixture, "85123A", "2011-W32", "2011-W31", "2011-W30")


def test_find_analogs_rejects_a_malformed_launch_date(ro_fixture: relate.Connection) -> None:
    env = ToolEnv(conn=ro_fixture, read_only=True)
    with pytest.raises(
        ToolError, match=r"launch must be a date in YYYY-MM-DD format, got '11/2011'"
    ):
        call_tool(env, "find_analogs", {"description": "tea set", "launch": "11/2011"})


def test_fva_report_rejects_bad_group(ro_fixture: relate.Connection) -> None:
    with pytest.raises(ToolError):
        tools.fva_report(ro_fixture, "customer")  # type: ignore[arg-type]


def test_find_analogs_day0_by_sku(ro_fixture: relate.Connection) -> None:
    out = tools.find_analogs(ro_fixture, sku="23300")
    assert out.launch == date(2011, 7, 18)  # first_sale of the launch product
    assert [a.sku for a in out.analogs] == ["85123A", "22423"]  # never the product itself
    assert all(a.sim is not None and a.shared_themes is not None for a in out.analogs)
    assert out.analogs[0].score >= out.analogs[1].score


def test_find_analogs_week1_by_sku(ro_fixture: relate.Connection) -> None:
    out = tools.find_analogs(ro_fixture, sku="23300", mode="week1")
    # customer 12346 bought 23300 in its launch week and 85123A long before
    assert [(a.sku, a.shared_customers, a.overlap, a.score) for a in out.analogs] == [
        ("85123A", 1, 1.0, 1.0)
    ]


def test_find_analogs_by_description_uses_injected_embedder(
    ro_fixture: relate.Connection, fake_embed: Callable[[list[str]], np.ndarray]
) -> None:
    calls: list[list[str]] = []

    def embed(texts: list[str]) -> np.ndarray:
        calls.append(texts)
        return fake_embed(texts)

    out = tools.find_analogs(ro_fixture, description="WHITE HEART HOLDER", embed=embed)
    assert calls == [["WHITE HEART HOLDER"]]
    assert out.sku is None and out.mode == "day0"
    assert out.analogs[0].sku == "85123A"
    assert out.analogs[0].shared_themes == 1  # HEART matched in the free text
    with pytest.raises(tools.ScopeError, match="complete curve before 2010-01-01"):
        # no curve complete by then (leakage rule L-b): a message, never an empty list
        tools.find_analogs(
            ro_fixture, description="WHITE HEART HOLDER", embed=embed, launch=date(2010, 1, 1)
        )


def test_find_analogs_argument_errors(ro_fixture: relate.Connection) -> None:
    with pytest.raises(ToolError, match="exactly one"):
        tools.find_analogs(ro_fixture)
    with pytest.raises(ToolError, match="exactly one"):
        tools.find_analogs(ro_fixture, sku="23300", description="x")
    with pytest.raises(ToolError, match=r"not a known product.*list_scope"):
        tools.find_analogs(ro_fixture, sku="NOPE")
    with pytest.raises(ToolError, match="week1"):
        tools.find_analogs(ro_fixture, description="x", mode="week1")


def test_cold_start_forecast(ro_fixture: relate.Connection) -> None:
    out = tools.cold_start_forecast(ro_fixture, "23300")
    assert out.launch_week == "2011-W29"
    assert [(p.target_week, p.horizon, p.value) for p in out.curve] == [
        ("2011-W29", 1, 4.0),
        ("2011-W30", 2, 5.0),
    ]
    assert [(a.sku, a.weight, a.rank) for a in out.analogs] == [
        ("85123A", 0.6, 1),
        ("22423", 0.4, 2),
    ]
    with pytest.raises(tools.ScopeError, match=r"in the forecast set.*forecast_history"):
        tools.cold_start_forecast(ro_fixture, "85123A")  # statistical product


def test_override_agent_reads(ro_fixture: relate.Connection) -> None:
    latest = tools.latest_forecasts(ro_fixture, "Olivia")
    assert latest.cycle == "2011-W31" and len(latest.forecasts) == 8
    adjusted = {(f.sku, f.target_week): f.override_delta_pct for f in latest.forecasts}
    assert adjusted[("85123A", "2011-W32")] == 0.2
    assert adjusted[("22423", "2011-W32")] is None  # Olivia's 22423 override is in cycle W30
    assert tools.planner_profile(ro_fixture, "Sam").persona == "sandbagger (simulated)"
    with pytest.raises(ToolError):
        tools.planner_profile(ro_fixture, "Nobody")


# ---------------------------------------------------------------- record_override


def _override_counts(conn: relate.Connection, override_id: str) -> tuple[int, int, int]:
    rows = conn.execute(
        "MATCH (o:Override {id: $id}) "
        "OPTIONAL MATCH (o)-[a:ADJUSTS]->(:Forecast) "
        "WITH o, count(a) AS adjusts "
        "OPTIONAL MATCH (:Planner)-[m:MADE]->(o) "
        "RETURN count(DISTINCT o) AS overrides, adjusts, count(m) AS made",
        {"id": override_id},
    ).fetchall()
    return rows[0]["overrides"], rows[0]["adjusts"], rows[0]["made"]


def test_record_override_twice_is_one_override(rw_fixture: relate.Connection) -> None:
    first = tools.record_override(rw_fixture, "85123A", "2011-W33", 0.1, "promo", "Sam")
    second = tools.record_override(rw_fixture, "85123A", "2011-W33", 0.1, "promo", "Sam")
    assert first == second
    assert first.override_id == "ovr:Sam:85123A:2011-W31:2011-W33"
    assert first.cycle == "2011-W31"  # the latest cycle's forecast
    assert first.adjusted_value == pytest.approx(first.value * 1.1)
    assert _override_counts(rw_fixture, first.override_id) == (1, 1, 1)


def test_record_override_update_keeps_one_edge(rw_fixture: relate.Connection) -> None:
    tools.record_override(rw_fixture, "22423", "2011-W34", 0.1, "promo", "Olivia")
    out = tools.record_override(rw_fixture, "22423", "2011-W34", -0.2, "stock risk", "Olivia")
    assert out.delta_pct == -0.2
    assert _override_counts(rw_fixture, out.override_id) == (1, 1, 1)
    row = rw_fixture.execute(
        "MATCH (o:Override {id: $id}) RETURN o.delta_pct AS d, o.reason AS r",
        {"id": out.override_id},
    ).fetchall()
    assert row == [{"d": -0.2, "r": "stock risk"}]


def test_record_override_retries_a_conflict(
    rw_fixture: relate.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A retryable error on the first attempt is retried; the second attempt commits once."""
    real = tools.run_query
    failed = []

    class Conflict(relate.OperationalError):
        retryable = True

    def flaky(conn, name, params=None):  # type: ignore[no-untyped-def]
        if name == "agent/record_override" and not failed:
            failed.append(1)
            real(conn, name, params)  # the write happens, then the transaction rolls back
            raise Conflict("write-write conflict")
        return real(conn, name, params)

    monkeypatch.setattr(tools, "run_query", flaky)
    stats = RetryStats()
    out = tools.record_override(rw_fixture, "85123A", "2011-W34", 0.05, "promo", "Sam", stats=stats)
    assert out.retries == 1 and stats.retries == 1 and stats.gave_up == 0
    assert _override_counts(rw_fixture, out.override_id) == (1, 1, 1)


@pytest.mark.parametrize("delta", [20.0, -1.0, 2.5])
def test_record_override_rejects_percent_like_delta(
    rw_fixture: relate.Connection, delta: float
) -> None:
    with pytest.raises(ToolError, match="fraction"):
        tools.record_override(rw_fixture, "85123A", "2011-W33", delta, "promo", "Sam")


def test_record_override_unknown_targets(rw_fixture: relate.Connection) -> None:
    with pytest.raises(ToolError):
        tools.record_override(rw_fixture, "NOPE", "2011-W33", 0.1, "promo", "Sam")
    with pytest.raises(ToolError):
        tools.record_override(rw_fixture, "85123A", "2011-W33", 0.1, "promo", "Nobody")
    with pytest.raises(ToolError):
        tools.record_override(rw_fixture, "23300", "2011-W29", 0.1, "promo", "Sam")  # cold-start
    assert rw_fixture.execute("MATCH (o:Override) RETURN count(o) AS n").fetchall() == [{"n": 3}]


def test_record_override_on_read_only_store_fails(ro_fixture: relate.Connection) -> None:
    with pytest.raises(relate.Error):
        tools.record_override(ro_fixture, "85123A", "2011-W33", 0.1, "promo", "Sam")


# ---------------------------------------------------------------- dispatch


def test_call_tool_default_set_is_read_only(rw_fixture: relate.Connection) -> None:
    env = ToolEnv(conn=rw_fixture)
    assert call_tool(env, "list_cycles", {}).model_dump()["latest"] == "2011-W31"  # type: ignore[index]
    with pytest.raises(ToolError, match="not allowed"):
        call_tool(
            env,
            "record_override",
            {
                "sku": "85123A",
                "target_week": "2011-W33",
                "delta_pct": 0.1,
                "reason": "x",
                "planner": "Sam",
            },
        )
    assert set(tools.PLANNER_TOOLS).isdisjoint(tools.WRITE_TOOLS)
