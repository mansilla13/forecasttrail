"""Planner and override tools: plain typed functions over named queries (WP7).

Every tool takes a Relate connection first, then typed arguments, and returns a pydantic model.
Each wraps one named query (`queries/<folder>/<name>.cypher`) through `graph.run_query`; the
analog tools add a key lookup (`agent/product`) for the launch date. The agent framework
(PydanticAI, MCP) wraps these functions and can be swapped without touching them.

Column contracts (docs/plan.md §3) are the only thing the tools rely on:
explain/history -> cycle, value, p10, p90; explain/change -> driver, factor, source, changes,
overrides; fva/by_planner -> planner, reason, n, mae_model, mae_final, fva; analog/day0 -> sku,
description, sim, shared_themes, score; analog/week1 -> sku, shared_customers, overlap, cosine
(score = cosine). Queries under queries/agent/ are listed in docs/plan.md §3.

`record_override` is the only write tool and belongs to the override agent only.
"""

from __future__ import annotations

import math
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
from forecasttrail.config import get_config, get_themes
from forecasttrail.graph import RetryStats, run_query, transaction, with_retry
from forecasttrail.graph.build import theme_matches

Embedder = Callable[[list[str]], np.ndarray]
GroupBy = Literal["planner", "reason"]
AnalogMode = Literal["day0", "week1"]

# Tool names by agent. The planner agent and the MCP server get PLANNER_TOOLS only.
PLANNER_TOOLS = (
    "list_cycles",
    "forecast_history",
    "explain_change",
    "fva_report",
    "find_analogs",
    "cold_start_forecast",
    "run_cypher",
)
OVERRIDE_READ_TOOLS = ("list_cycles", "latest_forecasts", "planner_profile")
WRITE_TOOLS = ("record_override",)


class CypherTimeoutError(ToolError):
    """run_cypher hit the statement timeout from settings [agent]."""


# ---------------------------------------------------------------- result models


class CycleInfo(BaseModel):
    cycle: str
    as_of: date | None
    model_version: str | None


class CycleList(BaseModel):
    cycles: list[CycleInfo]
    latest: str | None = Field(description="Id of the most recent cycle")


class HistoryPoint(BaseModel):
    cycle: str
    value: float
    p10: float | None
    p90: float | None


class ForecastHistory(BaseModel):
    sku: str
    target_week: str
    points: list[HistoryPoint] = Field(description="Value per cycle, newest cycle first")


class DriverChange(BaseModel):
    driver: str
    factor: float = Field(description="Multiplicative effect on the forecast, exp(delta SHAP)")
    source: str | None
    changes: list[str]
    overrides: list[str]


class ChangeExplanation(BaseModel):
    sku: str
    target_week: str
    cycle_from: str
    cycle_to: str
    drivers: list[DriverChange]


class FvaRow(BaseModel):
    group: str
    n: int
    mae_model: float
    mae_final: float
    fva: float = Field(description="mae_model - mae_final; positive = the override helped")


class FvaReport(BaseModel):
    group_by: GroupBy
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


def list_cycles(conn: relate.Connection) -> CycleList:
    """All planning cycles (id, as-of date, model version), oldest first."""
    cycles = [CycleInfo(**r) for r in run_query(conn, "agent/list_cycles")]
    return CycleList(cycles=cycles, latest=cycles[-1].cycle if cycles else None)


def forecast_history(conn: relate.Connection, sku: str, target_week: str) -> ForecastHistory:
    """The revision chain of one forecast: value and p10/p90 per cycle, newest first."""
    rows = run_query(conn, "explain/history", {"sku": sku, "week": target_week})
    return ForecastHistory(
        sku=sku, target_week=target_week, points=[HistoryPoint(**r) for r in rows]
    )


def explain_change(
    conn: relate.Connection, sku: str, target_week: str, cycle_from: str, cycle_to: str
) -> ChangeExplanation:
    """Top drivers of the change between two cycles, with sources, logged changes, overrides.

    Rows (explain/change, ADR-0016): up to 3 drivers by |log factor| (`horizon` excluded) and a
    `base_value` row (Cycle.base_value change, source `model`), largest |log factor| first."""
    rows = run_query(
        conn, "explain/change", {"sku": sku, "week": target_week, "c1": cycle_from, "c2": cycle_to}
    )
    return ChangeExplanation(
        sku=sku,
        target_week=target_week,
        cycle_from=cycle_from,
        cycle_to=cycle_to,
        drivers=[
            DriverChange(
                driver=r["driver"],
                factor=r["factor"],
                source=r["source"],
                changes=[c for c in r["changes"] or [] if c is not None],
                overrides=[o for o in r["overrides"] or [] if o is not None],
            )
            for r in rows
        ],
    )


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


def fva_report(conn: relate.Connection, group_by: GroupBy = "planner") -> FvaReport:
    """Forecast value added of planner overrides, per planner or per reason."""
    if group_by not in ("planner", "reason"):
        raise ToolError(f"group_by must be 'planner' or 'reason', got {group_by!r}")
    rows = run_query(conn, "fva/by_planner")
    return FvaReport(group_by=group_by, rows=regroup_fva(rows, group_by))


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
        raise ToolError(f"mode must be 'day0' or 'week1', got {mode!r}")
    k = cfg.analog.k
    if sku is not None:
        found = run_query(conn, "agent/product", {"sku": sku})
        if not found:
            raise ToolError(f"unknown SKU {sku!r}")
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
    return AnalogResult(
        mode="day0",
        sku=None,
        description=description,
        launch=start,
        analogs=[Analog(**r) for r in rows],
    )


def cold_start_forecast(conn: relate.Connection, sku: str) -> ColdStartForecast:
    """The cold-start curve of a launch product (weeks since launch) and its analog weights."""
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
) -> CypherResult:
    """Escape hatch: one read-only Cypher query, row cap and statement timeout from [agent]
    (explicit `row_cap`/`timeout_s` are clamped to those maxima).

    The query is checked (cypher_guard: tokenizer + EXPLAIN plan) before it runs, then runs in
    a transaction that is always rolled back. Open `conn` with read_only=True on a store path;
    on ':memory:' the rollback-only transaction is the documented equivalent.
    """
    cfg = get_config().agent
    # Callers (e.g. a replay file) may tighten the limits, never loosen them.
    cap = cfg.row_cap if row_cap is None else min(row_cap, cfg.row_cap)
    max_s = cfg.statement_timeout_s
    timeout = max_s if timeout_s is None else min(timeout_s, max_s)
    if not conn.autocommit:
        raise ToolError("run_cypher must not run inside an open transaction")
    check_read_only(conn, query)
    previous_timeout = conn.statement_timeout
    conn.statement_timeout = timeout
    conn.autocommit = False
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
            f"no statistical forecast for {sku} / {target_week}, or unknown planner {planner!r}"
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
    env only on the thread that opened `conn`) and an optional embedder for find_analogs."""

    conn: relate.Connection
    embed: Embedder | None = None
    retry_stats: RetryStats = field(default_factory=RetryStats)


ALL_TOOLS: dict[str, Callable[..., BaseModel]] = {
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
    """Run tool `name` with keyword `args` (as an LLM or a replay file gives them).

    `allowed` is the agent's tool set; the default is the read-only planner set, so a replay or
    MCP call can never reach record_override unless the caller opts in.
    """
    if name not in allowed or name not in ALL_TOOLS:
        raise ToolError(f"unknown or not allowed tool {name!r}")
    kwargs = dict(args)
    if name == "find_analogs":
        kwargs["embed"] = env.embed
        if isinstance(kwargs.get("launch"), str):
            kwargs["launch"] = date.fromisoformat(kwargs["launch"])
    if name == "record_override":
        kwargs["stats"] = env.retry_stats
    return ALL_TOOLS[name](env.conn, **kwargs)
