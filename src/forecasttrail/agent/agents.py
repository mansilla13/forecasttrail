"""PydanticAI wiring: the planner agent (read-only tools) and the override agent (one writer).

The LLM picks a tool and writes the answer; tools are the typed functions in agent/tools.py,
executed on a GraphWorker thread (thread-affine connection). Model ids come from Secrets
(FT_LLM_PROVIDER / FT_LLM_MODEL), never from code; tests pass TestModel / FunctionModel.
Tool errors (unknown SKU, rejected Cypher) go back to the model as a retry prompt.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import BaseModel
from pydantic_ai import Agent, ModelRetry, RunContext, Tool
from pydantic_ai.models import Model

from forecasttrail.agent.tools import (
    OVERRIDE_READ_TOOLS,
    PLANNER_TOOLS,
    WRITE_TOOLS,
    AnalogMode,
    AnalogResult,
    ChangeExplanation,
    ColdStartForecast,
    CycleList,
    CypherResult,
    ForecastHistory,
    FvaReport,
    GroupBy,
    LatestForecasts,
    OverrideRecord,
    PlannerProfile,
    ToolError,
)
from forecasttrail.agent.worker import GraphWorker
from forecasttrail.config import Secrets, get_secrets

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")  # keep stdout clean (MCP stdio, replays)

OVERRIDE_TOOLS = (*OVERRIDE_READ_TOOLS, *WRITE_TOOLS)

PLANNER_INSTRUCTIONS = """\
You help a demand planner understand forecasts in the ForecastTrail planning graph.
Answer only from tool results; every number you state must come from a tool call.
Use list_cycles to find cycle ids, forecast_history for a forecast's revisions,
explain_change for why it moved between two cycles, fva_report for whether overrides helped,
find_analogs and cold_start_forecast for new products. Use run_cypher (read-only) only when no
other tool fits. SHAP factors are multiplicative (factor 0.64 = -36%). Planner personas,
injected changes and overrides are simulated; say so when you cite them."""

OVERRIDE_INSTRUCTIONS = """\
You are the override agent acting for one planner (a simulated persona). Read the latest
cycle with latest_forecasts, read your persona with planner_profile, decide which forecasts
your persona's rule adjusts, and record each adjustment with record_override.
delta_pct is a fraction: 0.2 means +20%, -0.1 means -10%. Give a short reason.
Do not adjust a forecast you already overrode with the same delta. Report what you recorded."""


def model_id(secrets: Secrets | None = None, *, batch: bool = False) -> str:
    """'provider:model' from Secrets (FT_LLM_PROVIDER, FT_LLM_MODEL / FT_LLM_BATCH_MODEL)."""
    s = secrets or get_secrets()
    return f"{s.ft_llm_provider}:{s.ft_llm_batch_model if batch else s.ft_llm_model}"


async def _call(worker: GraphWorker, name: str, args: dict[str, Any], allowed: tuple[str, ...]):
    try:
        return await worker.acall_tool(name, args, allowed=allowed)
    except ToolError as err:
        raise ModelRetry(str(err)) from err


def _typed[M: BaseModel](result: BaseModel, model: type[M]) -> M:
    assert isinstance(result, model)
    return result


# ---------------------------------------------------------------- planner agent (read-only)


async def list_cycles(ctx: RunContext[GraphWorker]) -> CycleList:
    """List planning cycles (ids like 2011-W31, as-of dates, model versions) and the latest."""
    return _typed(await _call(ctx.deps, "list_cycles", {}, PLANNER_TOOLS), CycleList)


async def forecast_history(
    ctx: RunContext[GraphWorker], sku: str, target_week: str
) -> ForecastHistory:
    """Forecast value (and p10/p90) per cycle for one SKU and target week (ISO, 2011-W32)."""
    args = {"sku": sku, "target_week": target_week}
    return _typed(await _call(ctx.deps, "forecast_history", args, PLANNER_TOOLS), ForecastHistory)


async def explain_change(
    ctx: RunContext[GraphWorker], sku: str, target_week: str, cycle_from: str, cycle_to: str
) -> ChangeExplanation:
    """Why the forecast for sku/target_week changed between two cycles: top drivers with
    multiplicative factors, their data sources, logged changes and planner overrides."""
    args = {"sku": sku, "target_week": target_week, "cycle_from": cycle_from, "cycle_to": cycle_to}
    return _typed(await _call(ctx.deps, "explain_change", args, PLANNER_TOOLS), ChangeExplanation)


async def fva_report(ctx: RunContext[GraphWorker], group_by: GroupBy = "planner") -> FvaReport:
    """Forecast value added of overrides per planner or per reason (positive fva = helped)."""
    return _typed(
        await _call(ctx.deps, "fva_report", {"group_by": group_by}, PLANNER_TOOLS), FvaReport
    )


async def find_analogs(
    ctx: RunContext[GraphWorker],
    sku: str | None = None,
    description: str | None = None,
    mode: AnalogMode = "day0",
    launch: date | None = None,
) -> AnalogResult:
    """Analog products for a launch: give a sku (mode day0 = description similarity + themes +
    price, week1 = shared early customers) or a free-text description (day0 only)."""
    args: dict[str, Any] = {"sku": sku, "description": description, "mode": mode, "launch": launch}
    return _typed(await _call(ctx.deps, "find_analogs", args, PLANNER_TOOLS), AnalogResult)


async def cold_start_forecast(ctx: RunContext[GraphWorker], sku: str) -> ColdStartForecast:
    """Cold-start curve (weeks since launch) of a new product and the analogs and weights."""
    return _typed(
        await _call(ctx.deps, "cold_start_forecast", {"sku": sku}, PLANNER_TOOLS),
        ColdStartForecast,
    )


async def run_cypher(ctx: RunContext[GraphWorker], query: str) -> CypherResult:
    """Escape hatch: one read-only Cypher query (no parameters). Writes are rejected; results
    are capped (row cap) and the statement times out. Prefer the other tools."""
    return _typed(
        await _call(ctx.deps, "run_cypher", {"query": query}, PLANNER_TOOLS), CypherResult
    )


PLANNER_TOOL_FUNCS = (
    list_cycles,
    forecast_history,
    explain_change,
    fva_report,
    find_analogs,
    cold_start_forecast,
    run_cypher,
)


def build_planner_agent(model: Model | str | None = None) -> Agent[GraphWorker, str]:
    """Planner agent with the read-only tools only. `model` defaults to Secrets' model id."""
    return Agent(
        model or model_id(),
        deps_type=GraphWorker,
        instructions=PLANNER_INSTRUCTIONS,
        tools=list(PLANNER_TOOL_FUNCS),
        name="planner",
        defer_model_check=True,
    )


# ---------------------------------------------------------------- override agent (the writer)


@dataclass
class OverrideDeps:
    """The worker must hold a writable connection (the store's single writer, or Bolt later)."""

    worker: GraphWorker
    planner: str


async def latest_forecasts(ctx: RunContext[OverrideDeps]) -> LatestForecasts:
    """Statistical forecasts of the latest cycle, with your existing overrides."""
    args = {"planner": ctx.deps.planner}
    return _typed(
        await _call(ctx.deps.worker, "latest_forecasts", args, OVERRIDE_TOOLS), LatestForecasts
    )


async def planner_profile(ctx: RunContext[OverrideDeps]) -> PlannerProfile:
    """Your planner name and (simulated) persona: the rule you apply."""
    args = {"planner": ctx.deps.planner}
    return _typed(
        await _call(ctx.deps.worker, "planner_profile", args, OVERRIDE_TOOLS), PlannerProfile
    )


async def override_list_cycles(ctx: RunContext[OverrideDeps]) -> CycleList:
    """List planning cycles and the latest one."""
    return _typed(await _call(ctx.deps.worker, "list_cycles", {}, OVERRIDE_TOOLS), CycleList)


async def record_override(
    ctx: RunContext[OverrideDeps], sku: str, target_week: str, delta_pct: float, reason: str
) -> OverrideRecord:
    """Record your override on the latest-cycle forecast of sku/target_week. delta_pct is a
    fraction (0.2 = +20%). Recording the same forecast again updates your override."""
    args = {
        "sku": sku,
        "target_week": target_week,
        "delta_pct": delta_pct,
        "reason": reason,
        "planner": ctx.deps.planner,
    }
    return _typed(
        await _call(ctx.deps.worker, "record_override", args, OVERRIDE_TOOLS), OverrideRecord
    )


def build_override_agent(model: Model | str | None = None) -> Agent[OverrideDeps, str]:
    """Override agent: reads the latest cycle and its persona, writes with record_override.

    The planner comes from deps, not from the model, so the LLM cannot act for someone else.
    """
    return Agent(
        model or model_id(),
        deps_type=OverrideDeps,
        instructions=OVERRIDE_INSTRUCTIONS,
        tools=[
            Tool(override_list_cycles, name="list_cycles"),
            latest_forecasts,
            planner_profile,
            record_override,
        ],
        name="override",
        defer_model_check=True,
    )
