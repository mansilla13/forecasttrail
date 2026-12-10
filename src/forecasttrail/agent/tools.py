"""Planner and override tools: plain typed functions over named queries (WP7).

Every tool takes a Relate connection first, then typed arguments, and returns a pydantic model.
Each wraps one named query (`queries/<folder>/<name>.cypher`) through `graph.run_query`; the
analog tools add a key lookup (`agent/product`) for the launch date. The agent framework
(PydanticAI, MCP) wraps these functions and can be swapped without touching them.

Column contracts (docs/plan.md §3) are the only thing the tools rely on:
explain/history -> cycle, value, p10, p90 (returned as made_in_cycle, horizon_weeks, ...);
explain/change -> driver, factor, source, changes,
overrides; fva/by_planner -> planner, reason, n, mae_model, mae_final, fva; fva/override_errors
-> id, planner, reason, err_model, err_final (one row per override, id order); analog/day0 -> sku,
description, sim, shared_themes, score; analog/week1 -> sku, shared_customers, overlap, cosine
(score = cosine). Queries under queries/agent/ are listed in docs/plan.md §3.

`record_override` is the only write tool and belongs to the override agent only.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any, Literal

import numpy as np
import pandas as pd
import relate
from pydantic import BaseModel, Field

from forecasttrail.agent.cypher_guard import check_read_only
from forecasttrail.agent.errors import ToolError
from forecasttrail.config import EvalCfg, ProjectConfig, get_config, get_themes
from forecasttrail.experiments.stats import mean_ci, resample_counts
from forecasttrail.explain import (
    REMAINING,
    GroupedChange,
    change_week_readers,
    complete_rows,
    effect_ratio,
    group_changes,
)
from forecasttrail.forecast.calendar import week_monday
from forecasttrail.graph import RetryStats, run_query, transaction, with_retry
from forecasttrail.graph.build import theme_matches

Embedder = Callable[[list[str]], np.ndarray]
GroupBy = Literal["planner", "reason"]
AnalogMode = Literal["day0", "week1"]

# Tool names by agent. The planner agent and the MCP server get PLANNER_TOOLS only.
PLANNER_TOOLS = (
    "list_scope",
    "list_cycles",
    "forecast_history",
    "explain_change",
    "fva_report",
    "find_analogs",
    "cold_start_forecast",
    "run_cypher",
)
OVERRIDE_READ_TOOLS = ("list_cycles", "latest_forecasts", "planner_profile")
# Tools that run model-written text as Cypher: only ever on a read_only=True connection.
READ_ONLY_CONNECTION_TOOLS = ("run_cypher",)
WRITE_TOOLS = ("record_override",)


ExplainVersion = Literal["v1", "v2"]
EXPLAIN_VERSIONS: tuple[str, ...] = ("v1", "v2")
# Query parameters each explainer version needs beyond sku, week, c1, c2 (from settings).
EXPLAIN_PARAMS: dict[str, Callable[[ProjectConfig], dict[str, Any]]] = {
    "v1": lambda cfg: {},
    "v2": lambda cfg: {"eps": cfg.explain.lineage_epsilon},  # ADR-0022
}


class CypherTimeoutError(ToolError):
    """run_cypher hit the statement timeout from settings [agent]."""


class ScopeError(ToolError):
    """An input outside the planning scope (unknown SKU, cycle or week, wrong product kind).

    The message names the valid scope and points to list_scope; tools never answer such an
    input with an empty result."""


WEEK_ID = re.compile(r"^\d{4}-W(0[1-9]|[1-4]\d|5[0-3])$")
SCOPE_HINT = "call list_scope for the valid SKUs, cycles and weeks"


# ---------------------------------------------------------------- result models


class CycleInfo(BaseModel):
    cycle: str
    as_of: date | None
    model_version: str | None


class CycleList(BaseModel):
    cycles: list[CycleInfo]
    latest: str | None = Field(description="Id of the most recent cycle")


class HistoryPoint(BaseModel):
    made_in_cycle: str = Field(description="Planning cycle that produced this forecast")
    horizon_weeks: int = Field(
        description="Weeks from the cycle's own week to the target week (target = cycle + h)"
    )
    value: float
    p10: float | None
    p90: float | None


class ForecastHistory(BaseModel):
    sku: str
    for_target_week: str = Field(description="The week every row forecasts")
    meaning: str = Field(description="How to read the rows")
    points: list[HistoryPoint] = Field(
        description="One forecast of for_target_week per cycle that made it, newest cycle first"
    )


class DriverChange(BaseModel):
    driver: str
    factor: float = Field(
        description="Multiplicative effect on the forecast, exp(delta SHAP); on the "
        f"'{REMAINING}: ... (combined)' row, (later value / earlier value) / product of the "
        "other factors"
    )
    source: str | None
    overrides: list[str]
    combines: list[str] = Field(
        default_factory=list,
        description=f"Only on the '{REMAINING}: ... (combined)' row: the stored drivers it "
        "combines, as named in its label (those no other row lists, horizon included when "
        "stored); empty on every other row",
    )


class ChangeReach(BaseModel):
    driver: str = Field(description="A driver row (or base_value) that names the change")
    factor: float = Field(description="That driver's factor (as in drivers)")
    reads_changed_weeks: bool | None = Field(
        description="true: the change altered a week this driver reads for the later forecast "
        "(ADR-0022 read window); false: it does not read the changed weeks (it shares only the "
        "change's data source); null: base_value, a model change has no weeks"
    )


class NamedChange(BaseModel):
    # Owner rule: the ratio comes first and the stored effect, (value - value_cf) / value, is
    # not returned (it would read as a percent; 0.27 is x1.37). ADR-0020/0023, MOVED edges.
    effect_ratio: float | None = Field(
        description="value / value without the change (counterfactual): 1.37 means the forecast "
        "is 37% higher than without the change; null = no measurable effect"
    )
    vs_without_change: str | None = Field(
        description="effect_ratio as text, (ratio - 1) in percent, e.g. '+37.1% vs. without "
        "the change'; null = no measurable effect"
    )
    description: str = Field(description="The logged (simulated) change")
    effect_cycle: str | None = Field(
        description="The cycle whose forecast (same SKU and target week) effect_ratio refers to, "
        "where the change entered; equal to to_cycle means this forecast"
    )
    joint_with: int = Field(
        description="Other changes of the SKU booked in that cycle; > 0 means effect_ratio is "
        "their joint counterfactual"
    )
    reached_via: list[ChangeReach] = Field(
        description="The drivers that name this change: those that read the changed weeks "
        "first, then the rest, each group largest |log factor| first"
    )


class ChangeExplanation(BaseModel):
    sku: str
    for_target_week: str = Field(description="The week both compared forecasts are for")
    from_cycle: str = Field(description="Cycle that made the earlier forecast")
    to_cycle: str = Field(description="Cycle that made the later forecast")
    meaning: str = Field(description="How to read drivers and changes")
    version: str = Field(description="Explainer version: v1 source-level, v2 week-level lineage")
    drivers: list[DriverChange] = Field(
        description="Top drivers by |log factor| with base_value, then the remaining stored "
        "drivers combined; the factors multiply to the forecast ratio"
    )
    changes: list[NamedChange] = Field(
        default_factory=list,
        description="Each logged change named by a driver, once, in cause-ranking order",
    )


FvaVerdict = Literal["helped", "hurt", "did not help (CI includes 0)"]


class FvaRow(BaseModel):
    group: str
    n: int
    mae_model: float
    mae_final: float
    fva: float = Field(description="mae_model - mae_final; positive = the override helped")
    fva_lo: float | None = Field(
        default=None, description="Lower end of the 95% bootstrap CI of fva (over overrides)"
    )
    fva_hi: float | None = Field(
        default=None, description="Upper end of the 95% bootstrap CI of fva (over overrides)"
    )
    verdict: FvaVerdict | None = Field(
        default=None,
        description="From the CI: helped (fva_lo > 0), hurt (fva_hi < 0), otherwise "
        "'did not help (CI includes 0)'. Use these words.",
    )


class FvaReport(BaseModel):
    group_by: GroupBy
    meaning: str = Field(default="", description="How to read the rows")
    rows: list[FvaRow]


class Analog(BaseModel):
    sku: str
    description: str | None = None
    score: float
    sim: float | None = None
    shared_themes: int | None = None
    shared_customers: int | None = None
    overlap: float | None = None


class AnalogResult(BaseModel):
    mode: AnalogMode
    sku: str | None
    description: str | None
    launch: date
    analogs: list[Analog]


class AnalogWeight(BaseModel):
    sku: str
    description: str | None
    weight: float
    method: str | None
    rank: int | None


class CurvePoint(BaseModel):
    target_week: str
    horizon: int = Field(description="Weeks since launch (1 = launch week)")
    value: float
    p10: float | None
    p90: float | None


class ColdStartForecast(BaseModel):
    sku: str
    launch_week: str | None
    curve: list[CurvePoint]
    analogs: list[AnalogWeight]


class PageInfo(BaseModel):
    total: int = Field(description="Items in the whole list")
    offset: int
    shown: int
    truncated: bool = Field(description="True when more items exist than this page shows")
    next_offset: int | None = Field(description="offset of the next page, null on the last")


class ScopeSku(BaseModel):
    sku: str
    description: str | None


class ScopeLaunch(BaseModel):
    sku: str
    description: str | None
    first_sale: date
    cold_start: bool = Field(description="True when the store has its cold-start forecast")


class ScopePlanner(BaseModel):
    planner: str
    persona: str | None
    simulated: bool
    overrides: int


class Scope(BaseModel):
    forecast_skus: list[ScopeSku] = Field(description="SKUs with statistical forecasts (page)")
    forecast_skus_page: PageInfo
    cycles: list[CycleInfo]
    horizons: list[int] = Field(description="Weeks ahead a cycle forecasts (cycle week + h)")
    first_target_week: str | None
    last_target_week: str | None
    launches_validation: list[ScopeLaunch] = Field(description="Validation launches (page)")
    launches_validation_page: PageInfo
    launches_test: list[ScopeLaunch] = Field(description="Test launches (page)")
    launches_test_page: PageInfo
    planners: list[ScopePlanner] = Field(description="Planner personas (all simulated)")
    note: str


class CypherResult(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]
    truncated: bool = Field(description="True when more rows existed than the row cap")
    row_cap: int


class LatestForecast(BaseModel):
    cycle: str
    sku: str
    target_week: str
    horizon: int
    value: float
    p10: float | None
    p90: float | None
    override_delta_pct: float | None


class LatestForecasts(BaseModel):
    cycle: str | None
    forecasts: list[LatestForecast]


class PlannerProfile(BaseModel):
    planner: str
    persona: str | None


class OverrideRecord(BaseModel):
    override_id: str
    forecast_id: str
    cycle: str
    sku: str
    target_week: str
    planner: str
    delta_pct: float
    reason: str
    value: float
    adjusted_value: float
    retries: int = Field(description="Write conflicts retried while recording")


# ---------------------------------------------------------------- read tools


@dataclass(frozen=True)
class ScopeSummary:
    cycles: int
    first_cycle: str | None
    last_cycle: str | None
    skus: int
    first_week: str | None
    last_week: str | None
    horizons: list[int]

    def text(self) -> str:
        return (
            f"{self.skus} forecast SKUs, cycles {self.first_cycle}..{self.last_cycle}, "
            f"target weeks {self.first_week}..{self.last_week}"
        )


def scope_summary(conn: relate.Connection) -> ScopeSummary:
    rows = run_query(conn, "agent/scope_summary")
    if not rows:
        return ScopeSummary(0, None, None, 0, None, None, [])
    return ScopeSummary(**rows[0])


def _out_of_scope(conn: relate.Connection, message: str) -> ScopeError:
    return ScopeError(f"{message} ({scope_summary(conn).text()}); {SCOPE_HINT}")


def check_week_id(conn: relate.Connection, week: str, what: str = "week") -> None:
    if not isinstance(week, str) or not WEEK_ID.match(week):
        raise _out_of_scope(
            conn, f"{what} {week!r} is not a zero-padded ISO week id like 2011-W05 or 2011-W40"
        )


def sku_scope(conn: relate.Connection, sku: str) -> dict[str, Any]:
    return run_query(conn, "agent/sku_scope", {"sku": sku})[0]


def check_known_sku(conn: relate.Connection, sku: str) -> dict[str, Any]:
    info = sku_scope(conn, sku)
    if not info["known"]:
        raise _out_of_scope(conn, f"SKU {sku!r} is not a known product")
    return info


def check_forecast_sku(conn: relate.Connection, sku: str) -> dict[str, Any]:
    """The SKU must be in the forecast set (it has statistical forecasts)."""
    info = check_known_sku(conn, sku)
    if info["statistical"] == 0:
        if info["cold_start"] > 0:
            raise _out_of_scope(
                conn,
                f"SKU {sku} is a launch product: it has a cold-start forecast, not statistical "
                "forecasts (use cold_start_forecast)",
            )
        raise _out_of_scope(conn, f"SKU {sku} is not in the forecast set")
    return info


def check_cycle_id(conn: relate.Connection, cycle: str, what: str = "cycle") -> None:
    check_week_id(conn, cycle, what)
    known = {r["cycle"] for r in run_query(conn, "agent/list_cycles")}
    if cycle not in known:
        raise _out_of_scope(conn, f"{what} {cycle} is not a planning cycle")


def _page(total: int, offset: int, shown: int) -> PageInfo:
    nxt = offset + shown
    return PageInfo(
        total=total,
        offset=offset,
        shown=shown,
        truncated=nxt < total,
        next_offset=nxt if nxt < total else None,
    )


def list_scope(conn: relate.Connection, offset: int = 0, limit: int | None = None) -> Scope:
    """Valid inputs for every tool: forecast SKUs, cycles, horizons, target weeks, launch
    products (validation / test windows) and the simulated planners. The SKU and launch lists
    are paged: at most [agent] scope_page_size items from `offset`; PageInfo says when a list
    is truncated and where the next page starts."""
    cfg = get_config()
    cap = cfg.agent.scope_page_size
    if offset < 0:
        raise ToolError(f"offset must be >= 0, got {offset}")
    if limit is not None and limit <= 0:
        raise ToolError(f"limit must be a positive number of items, got {limit}")
    n = cap if limit is None else min(limit, cap)
    summary = scope_summary(conn)
    skus = run_query(conn, "agent/scope_skus", {"offset": offset, "limit": n})[0]
    sc = cfg.scope
    windows = {
        "validation": (sc.validation_launch_from, sc.validation_launch_to),
        "test": (sc.test_launch_from, sc.test_launch_to),
    }
    launches = {
        name: run_query(
            conn,
            "agent/scope_launches",
            {
                "from": date.fromisoformat(lo),
                "to": date.fromisoformat(hi),
                "offset": offset,
                "limit": n,
            },
        )[0]
        for name, (lo, hi) in windows.items()
    }
    planners = [
        ScopePlanner(
            planner=r["name"],
            persona=r["persona"],
            simulated=bool(r["simulated"]) or str(r["persona"] or "").startswith("simulated"),
            overrides=int(r["overrides"]),
        )
        for r in run_query(conn, "sim/planners")
    ]
    val, test = launches["validation"], launches["test"]
    return Scope(
        forecast_skus=[ScopeSku(**x) for x in skus["skus"]],
        forecast_skus_page=_page(skus["total"], offset, len(skus["skus"])),
        cycles=list_cycles(conn).cycles,
        horizons=summary.horizons,
        first_target_week=summary.first_week,
        last_target_week=summary.last_week,
        launches_validation=[ScopeLaunch(**x) for x in val["launches"]],
        launches_validation_page=_page(val["total"], offset, len(val["launches"])),
        launches_test=[ScopeLaunch(**x) for x in test["launches"]],
        launches_test_page=_page(test["total"], offset, len(test["launches"])),
        planners=planners,
        note=(
            f"Week and cycle ids are zero-padded ISO weeks (2011-W05). A cycle forecasts its "
            f"week + each horizon. Lists show at most {cap} items per call; pass offset to page. "
            "Validation launches (settings [scope]) tune the analog method; cold-start forecasts "
            "exist for test launches. Planners, their overrides and injected changes are "
            "simulated."
        ),
    )


def list_cycles(conn: relate.Connection) -> CycleList:
    """All planning cycles (id, as-of date, model version), oldest first."""
    cycles = [CycleInfo(**r) for r in run_query(conn, "agent/list_cycles")]
    return CycleList(cycles=cycles, latest=cycles[-1].cycle if cycles else None)


def forecast_history(conn: relate.Connection, sku: str, target_week: str) -> ForecastHistory:
    """The revision chain of one forecast: value and p10/p90 (nominal 80% prediction interval
    for actual sales) per cycle, newest first.

    Out-of-scope inputs (unknown or launch SKU, bad or unforecast week) raise ScopeError."""
    check_week_id(conn, target_week, "target_week")
    check_forecast_sku(conn, sku)
    rows = run_query(conn, "explain/history", {"sku": sku, "week": target_week})
    if not rows:
        raise _out_of_scope(conn, f"no cycle forecasts SKU {sku} for target week {target_week}")
    return ForecastHistory(
        sku=sku,
        for_target_week=target_week,
        meaning=(
            f"Each row is the forecast for target week {target_week} as produced in planning "
            "cycle made_in_cycle, horizon_weeks ahead; together they show how the forecast for "
            "that week was revised. p10-p90 is a nominal 80% prediction interval for actual sales "
            "(not a confidence interval)."
        ),
        points=[_history_point(r, target_week) for r in rows],
    )


def _history_point(r: Mapping[str, Any], target_week: str) -> HistoryPoint:
    """explain/history row (cycle, value, p10, p90; plan §3) with self-describing names.
    horizon_weeks = target week - cycle week (calendar convention: target = cycle week + h)."""
    h = (week_monday(target_week) - week_monday(r["cycle"])).days // 7
    return HistoryPoint(
        made_in_cycle=r["cycle"], horizon_weeks=h, value=r["value"], p10=r["p10"], p90=r["p90"]
    )


def explain_query(version: str | None = None) -> tuple[str, str]:
    """(version, query name) for explain_change: `version` or settings [agent]
    explain_default_version, mapped by [agent] explain_queries (never built from text)."""
    cfg = get_config()
    v = version or cfg.agent.explain_default_version
    if v not in EXPLAIN_VERSIONS:
        raise ToolError(f"explain version must be 'v1' or 'v2', got {v!r}")
    name = cfg.agent.explain_queries.get(v)
    if name is None or not (cfg.paths.queries_dir / f"{name}.cypher").is_file():
        have = ", ".join(sorted(cfg.agent.explain_queries)) or "none"
        raise ToolError(
            f"explain version {v} is not available in this build (available: {have}); "
            "v1 is the source-level explainer"
        )
    return v, name


def explain_change(  # noqa: PLR0917 - signature from the design doc + version
    conn: relate.Connection,
    sku: str,
    target_week: str,
    cycle_from: str,
    cycle_to: str,
    version: ExplainVersion | None = None,
) -> ChangeExplanation:
    """Top drivers of the change between two cycles, with sources, logged changes, overrides.

    Rows (explain/change, ADR-0016): up to 3 drivers by |log factor| (`horizon` excluded) and a
    `base_value` row (Cycle.base_value change, source `model`), largest |log factor| first, then
    one "remaining stored drivers (combined)" row (explain.complete_rows) so that the factors
    multiply to value(cycle_to) / value(cycle_from).
    Both cycles must forecast the SKU for the week (else ScopeError naming those that do).
    `version` selects the explainer (v1 explain/change, v2 explain/change_lineage when this
    build has it); default settings [agent] explain_default_version."""
    v, query = explain_query(version)
    check_cycle_id(conn, cycle_from, "cycle_from")
    check_cycle_id(conn, cycle_to, "cycle_to")
    if cycle_from == cycle_to:
        raise ToolError(f"cycle_from and cycle_to are both {cycle_from}; give two cycles")
    if cycle_from > cycle_to:  # ISO week ids (YYYY-Www) sort chronologically as strings
        raise ToolError(f"cycle_from ({cycle_from}) must be earlier than cycle_to ({cycle_to})")
    history = forecast_history(conn, sku, target_week)
    have = sorted(p.made_in_cycle for p in history.points)
    missing = [c for c in (cycle_from, cycle_to) if c not in have]
    if missing:
        raise _out_of_scope(
            conn,
            f"cycle {', '.join(missing)} has no forecast of SKU {sku} for {target_week}; "
            f"the cycles that forecast it are {', '.join(have)}",
        )
    params = {"sku": sku, "week": target_week, "c1": cycle_from, "c2": cycle_to}
    rows = complete_rows(
        conn, run_query(conn, query, {**params, **EXPLAIN_PARAMS[v](get_config())}), params
    )
    readers = change_week_readers(conn, params)  # reads_changed_weeks (ADR-0022 windows)
    return ChangeExplanation(
        sku=sku,
        for_target_week=target_week,
        from_cycle=cycle_from,
        to_cycle=cycle_to,
        meaning=(
            f"Why the forecast for target week {target_week} moved between the forecast made in "
            f"cycle {cycle_from} and the one made in cycle {cycle_to}: each driver's factor is its "
            "multiplicative effect on that move (1.14 = +14%), and all factors multiply to "
            f"value({cycle_to}) / value({cycle_from}). OTHER is the model's unlisted SHAP "
            "residual: the features outside each forecast's stored top drivers. The last row, "
            f"'{REMAINING}: <names> (combined)', is a separate row: it combines the stored "
            "drivers that no other row lists, named in its label and in combines (OTHER is "
            "among them when it is not listed above; horizon is among them when stored, since "
            "forecasts made in different cycles differ in horizon by construction); it has no "
            "source and names no change. changes lists each logged "
            "change "
            "once, with effect_ratio = value \u00f7 value without the change (\u00d71.37 means "
            "the forecast is 37.1% higher than without the change), measured on the forecast of "
            "effect_cycle, and reached_via, the drivers that name it, each marked "
            "reads_changed_weeks (true: the driver reads a week the change altered; false: it "
            "does not read the changed weeks; null: model change), readers listed first."
        ),
        version=v,
        drivers=[_driver_change(r) for r in rows],
        changes=[_named_change(g) for g in group_changes(rows, readers)],
    )


def _driver_change(r: Mapping[str, Any]) -> DriverChange:
    """One explain/change(_lineage) row; its changes are in ChangeExplanation.changes."""
    return DriverChange(
        driver=r["driver"],
        factor=r["factor"],
        source=r["source"],
        overrides=[o for o in r["overrides"] or [] if o is not None],
        combines=list(r.get("combines") or []),
    )


def _named_change(g: GroupedChange) -> NamedChange:
    i = g.item
    via = [ChangeReach(driver=c.driver, factor=c.factor, reads_changed_weeks=c.reads_changed_weeks)
           for c in g.reached_via]  # fmt: skip
    ratio = effect_ratio(i.effect)
    vs = None if ratio is None else f"{(ratio - 1.0) * 100:+.1f}% vs. without the change"
    return NamedChange(effect_ratio=ratio, vs_without_change=vs, description=i.description,
                       effect_cycle=i.effect_cycle, joint_with=i.joint_with,
                       reached_via=via)  # fmt: skip


def regroup_fva(rows: Sequence[Mapping[str, Any]], group_by: GroupBy) -> list[FvaRow]:
    """Re-aggregate fva/by_planner rows (planner x reason) to one row per planner or reason.

    Exact: MAE over a union of groups is the n-weighted mean of the group MAEs. Sorted by fva
    ascending (worst first), as the query does.
    """
    acc: dict[str, list[float]] = {}
    for r in rows:
        n = int(r["n"])
        a = acc.setdefault(str(r[group_by]), [0, 0.0, 0.0])
        a[0] += n
        a[1] += n * float(r["mae_model"])
        a[2] += n * float(r["mae_final"])
    out = [
        FvaRow(group=g, n=int(n), mae_model=m / n, mae_final=f / n, fva=(m - f) / n)
        for g, (n, m, f) in acc.items()
        if n > 0
    ]
    return sorted(out, key=lambda r: (r.fva, r.group))


def fva_verdict(lo: float, hi: float) -> FvaVerdict:
    """Plain verdict from the FVA CI: helped if lo > 0, hurt if hi < 0, else it did not help."""
    if lo > 0:
        return "helped"
    if hi < 0:
        return "hurt"
    return "did not help (CI includes 0)"


def with_fva_cis(
    rows: Sequence[FvaRow], errors: pd.DataFrame, group_by: GroupBy, ev: EvalCfg
) -> list[FvaRow]:
    """`rows` (regroup_fva output, worst first) with a bootstrap CI on fva and its verdict.

    The FVA protocol of `ft eval fva` (and of eval/report.md): seeded percentile bootstrap over
    the overrides of each group, paired (an override's model and final error stay together),
    `ev.bootstrap_resamples` resamples with seed `ev.bootstrap_seed + position of the row`.
    errors: one row per override in override id order (the resampling order) with the group_by
    column, err_model and err_final; they must reproduce each row's n and fva.
    """
    out = []
    for i, row in enumerate(rows):
        e = errors.loc[errors[group_by] == row.group]
        diff = (e["err_model"] - e["err_final"]).to_numpy(dtype=float)
        if len(diff) != row.n or not math.isclose(float(diff.mean()), row.fva, abs_tol=1e-9):
            raise RuntimeError(f"per-override errors do not reproduce fva/by_planner: {row}")
        counts = resample_counts(len(diff), ev.bootstrap_resamples, ev.bootstrap_seed + i)
        ci = mean_ci(diff, counts, ev.ci_level)
        verdict = fva_verdict(ci.lo, ci.hi)
        out.append(row.model_copy(update={"fva_lo": ci.lo, "fva_hi": ci.hi, "verdict": verdict}))
    return out


def fva_report(conn: relate.Connection, group_by: GroupBy = "planner") -> FvaReport:
    """Forecast value added of planner overrides, per planner or per reason, each row with its
    95% bootstrap CI (fva_lo, fva_hi) and a verdict from the CI (same protocol as eval/report.md:
    a negative fva whose CI includes 0 did not help; it is not shown to hurt)."""
    if group_by not in ("planner", "reason"):
        raise ToolError(f"group_by must be 'planner' or 'reason', got {group_by!r}")
    rows = run_query(conn, "fva/by_planner")
    if not rows:
        raise ScopeError("no planner overrides in this store, so there is no FVA to report")
    ev = get_config().eval
    errors = pd.DataFrame(run_query(conn, "fva/override_errors"))
    level = f"{ev.ci_level:.0%}"
    return FvaReport(
        group_by=group_by,
        meaning=(
            "fva = MAE of the model minus MAE after the override (units; positive = the "
            f"override helped). fva_lo-fva_hi is its {level} bootstrap confidence interval over "
            "the overrides. Say it with verdict: 'helped' (fva_lo > 0), 'hurt' (fva_hi < 0), "
            "otherwise 'did not help (CI includes 0)'; a negative fva whose CI includes 0 did "
            "not help, it is not shown to hurt. Planners are simulated personas. "
            "informed_planner reads realized actuals, so its gain is by construction, not "
            "planner skill: say so whenever you report it as helped."
        ),
        rows=with_fva_cis(regroup_fva(rows, group_by), errors, group_by, ev),
    )


def iso_week(day: date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def description_themes(description: str) -> list[str]:
    """Curated themes whose keywords appear as whole words in the description."""
    df = theme_matches(pd.DataFrame({"sku": ["_"], "description": [description]}), get_themes())
    return sorted(df["theme"].tolist())


def _embed_default(texts: list[str]) -> np.ndarray:
    from forecasttrail.analog import embed_descriptions  # noqa: PLC0415 - loads fastembed

    return embed_descriptions(texts)


def find_analogs(
    conn: relate.Connection,
    sku: str | None = None,
    description: str | None = None,
    mode: AnalogMode = "day0",
    *,
    launch: date | None = None,
    embed: Embedder | None = None,
) -> AnalogResult:
    """Ranked analog products for a launch: by SKU (day0 or week1) or by free-text description
    (day0 only; the description is embedded with `embed`, default fastembed, loaded lazily)."""
    cfg = get_config()
    if (sku is None) == (description is None):
        raise ToolError("give exactly one of sku or description")
    if mode not in ("day0", "week1"):
        raise ToolError(
            f"mode must be 'day0' (description, themes, price) or 'week1' (first-week "
            f"customers), got {mode!r}"
        )
    k = cfg.analog.k
    if sku is not None:
        found = run_query(conn, "agent/product", {"sku": sku})
        if not found:
            raise _out_of_scope(conn, f"SKU {sku!r} is not a known product")
        product = found[0]
        start: date = launch or product["first_sale"]
        if mode == "day0":
            params = {
                "new": sku,
                "launch": start,
                "w_theme": cfg.analog.w_theme,
                "w_price": cfg.analog.w_price,
                "k": k,
            }
            rows = run_query(conn, "analog/day0", params)
        else:
            params = {
                "new": sku,
                "launch": start,
                "launch_week": iso_week(start),
                "k": k,
            }
            rows = run_query(conn, "analog/week1", params)
            rows = [{**r, "score": r["cosine"]} for r in rows]  # week1 ranks by cosine
        if not rows:
            why = (
                "no eligible analog (complete 8-week curve before the launch) shares a "
                "first-week customer"
                if mode == "week1"
                else "no eligible analog (complete 8-week curve before the launch)"
            )
            raise ScopeError(
                f"no {mode} analogs for SKU {sku} launched {start}: {why}; try the other mode, "
                f"or a launch product from list_scope"
            )
        return AnalogResult(
            mode=mode,
            sku=sku,
            description=product["description"],
            launch=start,
            analogs=[Analog(**r) for r in rows],
        )
    assert description is not None
    if mode != "day0":
        raise ToolError("week1 analogs need a product with sales (give a sku)")
    vec = (embed or _embed_default)([description])[0]
    start = launch or cfg.agent.analog_text_launch
    params = {
        "emb": [float(x) for x in vec],
        "dims": len(vec),
        "launch": start,
        "themes": description_themes(description),
        "w_theme": cfg.analog.w_theme,
        "k": k,
    }
    rows = run_query(conn, "agent/analogs_by_text", params)
    if not rows:
        raise ScopeError(f"no analogs with a complete curve before {start} match the description")
    return AnalogResult(
        mode="day0",
        sku=None,
        description=description,
        launch=start,
        analogs=[Analog(**r) for r in rows],
    )


def cold_start_forecast(conn: relate.Connection, sku: str) -> ColdStartForecast:
    """The cold-start curve of a launch product (weeks since launch) and its analog weights."""
    info = check_known_sku(conn, sku)
    if info["cold_start"] == 0:
        if info["statistical"] > 0:
            raise _out_of_scope(
                conn,
                f"SKU {sku} is in the forecast set: it has statistical forecasts, not a "
                "cold-start forecast (use forecast_history)",
            )
        raise _out_of_scope(
            conn,
            f"SKU {sku} has no cold-start forecast (they exist for the test launches)",
        )
    rows = run_query(conn, "agent/cold_start", {"sku": sku})
    analogs: dict[str, AnalogWeight] = {}
    for r in rows:
        for a in r["analogs"] or []:
            analogs.setdefault(a["sku"], AnalogWeight(**a))
    return ColdStartForecast(
        sku=sku,
        launch_week=rows[0]["cycle"] if rows else None,
        curve=[
            CurvePoint(**{k: r[k] for k in ("target_week", "horizon", "value", "p10", "p90")})
            for r in rows
        ],
        analogs=sorted(analogs.values(), key=lambda a: (a.rank is None, a.rank, a.sku)),
    )


def jsonable(value: Any) -> Any:  # noqa: PLR0911 - one return per value type
    """Relate values to JSON-friendly Python: nodes and relationships to dicts, dates to ISO
    strings, vectors to a short marker (they are long and useless in an answer)."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, date | datetime | time):
        return value.isoformat()
    if isinstance(value, relate.Node):
        return {"labels": list(value.labels), "properties": jsonable(dict(value.items()))}
    if isinstance(value, relate.Relationship):
        return {"type": value.type, "properties": jsonable(dict(value.items()))}
    if isinstance(value, relate.Vector):
        return f"<vector, {value.dimension} dims>"
    if isinstance(value, Mapping):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in value]
    return str(value)


def run_cypher(
    conn: relate.Connection,
    query: str,
    *,
    row_cap: int | None = None,
    timeout_s: float | None = None,
    read_only: bool = False,
) -> CypherResult:
    """Escape hatch: one read-only Cypher query, row cap and statement timeout from [agent]
    (explicit `row_cap`/`timeout_s` are clamped to those maxima; <= 0 is rejected).

    The query is checked (cypher_guard: tokenizer + EXPLAIN plan) before it runs. With
    `read_only=True` (`conn` opened read_only=True: the planner agent, MCP and CLI path through
    call_tool) it runs in auto-commit mode, so the connection refuses any write at once
    ("WriteOnReadOnlyAccessDatabase"). relate-db 1.5.0 lets a read-only connection stage a
    write inside an explicit transaction and refuses it only at commit, so an explicit
    transaction would hide that refusal (WP7b finding, ADR-0013). Otherwise (':memory:' in
    tests) it runs in a transaction that is always rolled back.
    """
    cfg = get_config().agent
    if row_cap is not None and row_cap <= 0:
        raise ToolError(f"row_cap must be a positive number of rows, got {row_cap}")
    if timeout_s is not None and not timeout_s > 0:  # also rejects NaN
        raise ToolError(f"timeout_s must be a positive number of seconds, got {timeout_s}")
    # Callers may tighten the limits, never loosen them.
    cap = cfg.row_cap if row_cap is None else min(row_cap, cfg.row_cap)
    max_s = cfg.statement_timeout_s
    timeout = max_s if timeout_s is None else min(timeout_s, max_s)
    if not conn.autocommit:
        raise ToolError("run_cypher must not run inside an open transaction")
    check_read_only(conn, query)
    previous_timeout = conn.statement_timeout
    conn.statement_timeout = timeout
    conn.autocommit = read_only  # read-only: auto-commit, refused at once; else rollback-only
    try:
        cursor = conn.execute(query)
        columns = [str(c) for c in cursor.columns]
        rows = cursor.fetchmany(cap + 1)
    except relate.OperationalError as err:
        if "timed out" in str(err):
            raise CypherTimeoutError(f"query exceeded the {timeout:g} s statement timeout") from err
        raise ToolError(str(err).splitlines()[0]) from err
    except relate.Error as err:
        raise ToolError(str(err).splitlines()[0]) from err
    finally:
        if not conn.autocommit:
            conn.rollback()
        conn.autocommit = True
        conn.statement_timeout = previous_timeout
    return CypherResult(
        columns=columns,
        rows=[jsonable(dict(r)) for r in rows[:cap]],
        truncated=len(rows) > cap,
        row_cap=cap,
    )


def latest_forecasts(conn: relate.Connection, planner: str) -> LatestForecasts:
    """Override agent: statistical forecasts of the latest cycle, with this planner's overrides."""
    rows = [
        LatestForecast(**r) for r in run_query(conn, "agent/latest_forecasts", {"planner": planner})
    ]
    return LatestForecasts(cycle=rows[0].cycle if rows else None, forecasts=rows)


def planner_profile(conn: relate.Connection, planner: str) -> PlannerProfile:
    """Override agent: the planner and their (simulated) persona."""
    rows = run_query(conn, "agent/planner", {"planner": planner})
    if not rows:
        raise ToolError(f"unknown planner {planner!r}")
    return PlannerProfile(**rows[0])


# ---------------------------------------------------------------- the write tool


def record_override(  # noqa: PLR0917 - signature from the design doc
    conn: relate.Connection,
    sku: str,
    target_week: str,
    delta_pct: float,
    reason: str,
    planner: str,
    *,
    stats: RetryStats | None = None,
) -> OverrideRecord:
    """Record a planner override on the latest-cycle forecast of (sku, target_week).

    `delta_pct` is a fraction (0.2 = +20%, -0.1 = -10%), bounded by settings [agent]. One
    transaction under graph.with_retry; the MERGE on a deterministic Override id makes a retried
    or repeated call update the same Override (one Override, one ADJUSTS, one MADE).
    """
    cfg = get_config().agent
    if not cfg.override_delta_min <= delta_pct <= cfg.override_delta_max:
        raise ToolError(
            f"delta_pct {delta_pct} outside [{cfg.override_delta_min}, {cfg.override_delta_max}]; "
            "it is a fraction (0.2 = +20%)"
        )
    if not reason.strip():
        raise ToolError("reason is required")
    stats = stats if stats is not None else RetryStats()
    before = stats.retries
    params = {
        "sku": sku,
        "target_week": target_week,
        "planner": planner,
        "delta_pct": float(delta_pct),
        "reason": reason,
    }

    def work() -> list[dict[str, Any]]:
        with transaction(conn) as tx:
            return run_query(tx, "agent/record_override", params)

    rows = with_retry(work, stats=stats)
    if not rows:
        raise ToolError(
            f"no open statistical forecast for {sku} / {target_week} (the week must be after "
            f"the latest cycle and forecast by a cycle), or unknown planner {planner!r}; "
            "latest_forecasts lists the forecasts you can adjust"
        )
    r = rows[0]
    return OverrideRecord(
        override_id=r["override_id"],
        forecast_id=r["forecast_id"],
        cycle=r["cycle"],
        sku=sku,
        target_week=target_week,
        planner=planner,
        delta_pct=float(delta_pct),
        reason=reason,
        value=r["value"],
        adjusted_value=r["adjusted_value"],
        retries=stats.retries - before,
    )


# ---------------------------------------------------------------- dispatch by name


@dataclass
class ToolEnv:
    """What a tool call needs besides its arguments: the connection (thread-affine: use the
    env only on the thread that opened `conn`) and an optional embedder for find_analogs.

    `read_only` says the connection was opened with read_only=True (relate.Connection does not
    expose it, so the opener declares it). run_cypher refuses to run on any other env."""

    conn: relate.Connection
    embed: Embedder | None = None
    read_only: bool = False
    retry_stats: RetryStats = field(default_factory=RetryStats)


ALL_TOOLS: dict[str, Callable[..., BaseModel]] = {
    "list_scope": list_scope,
    "list_cycles": list_cycles,
    "forecast_history": forecast_history,
    "explain_change": explain_change,
    "fva_report": fva_report,
    "find_analogs": find_analogs,
    "cold_start_forecast": cold_start_forecast,
    "run_cypher": run_cypher,
    "latest_forecasts": latest_forecasts,
    "planner_profile": planner_profile,
    "record_override": record_override,
}


def call_tool(
    env: ToolEnv, name: str, args: Mapping[str, Any], *, allowed: tuple[str, ...] = PLANNER_TOOLS
) -> BaseModel:
    """Run tool `name` with keyword `args` (as an LLM or an MCP client gives them).

    `allowed` is the agent's tool set; the default is the read-only planner set, so an MCP or
    planner call can never reach record_override unless the caller opts in.
    """
    if name not in allowed or name not in ALL_TOOLS:
        raise ToolError(f"unknown or not allowed tool {name!r}")
    if name in READ_ONLY_CONNECTION_TOOLS and not env.read_only:
        raise ToolError(
            f"{name} runs only on a read-only connection (open the store with read_only=True)"
        )
    kwargs = dict(args)
    if name == "find_analogs":
        kwargs["embed"] = env.embed
        if isinstance(kwargs.get("launch"), str):
            try:
                kwargs["launch"] = date.fromisoformat(kwargs["launch"])
            except ValueError as err:
                raise ToolError(
                    f"launch must be a date in YYYY-MM-DD format, got {kwargs['launch']!r}"
                ) from err
    if name == "record_override":
        kwargs["stats"] = env.retry_stats
    if name == "run_cypher":
        kwargs["read_only"] = env.read_only
    return ALL_TOOLS[name](env.conn, **kwargs)
