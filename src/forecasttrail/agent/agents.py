"""PydanticAI wiring: the planner agent (read-only tools) and the override agent (one writer).

The LLM picks a tool and writes the answer; tools are the typed functions in agent/tools.py,
executed on a GraphWorker thread (thread-affine connection). The model comes from agent/llm.py
(settings [llm], default local Ollama; FT_LLM_PROVIDER / FT_LLM_MODEL in .env), never from code;
tests pass TestModel / FunctionModel. The planner agent only ever runs on a read-only worker.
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

from forecasttrail.agent.llm import build_model, model_settings, strip_think, strip_think_args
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
    ExplainVersion,
    ForecastHistory,
    FvaReport,
    GroupBy,
    LatestForecasts,
    OverrideRecord,
    PlannerProfile,
    Scope,
    ToolError,
)
from forecasttrail.agent.worker import GraphWorker

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")  # keep stdout clean (MCP stdio)

OVERRIDE_TOOLS = (*OVERRIDE_READ_TOOLS, *WRITE_TOOLS)

PLANNER_INSTRUCTIONS = """\
You help a demand planner understand forecasts in the ForecastTrail planning graph.
Glossary:
- cycle: a weekly planning run (id = its ISO week, e.g. 2011-W37) that produces forecasts.
- target week: the week being forecast; many cycles forecast the same target week.
- horizon: weeks from the cycle's week to the target week (target week = cycle week + horizon).
- p10-p90: a nominal 80% prediction interval for actual sales (not a confidence interval).
Answer only from tool results; every number you state must come from a tool call.
Use list_scope to find valid SKUs, cycles, weeks, launch products and planners; a tool error
that names the valid scope means the input was outside it. Use list_cycles to find cycle ids,
forecast_history for a forecast's revisions (every row is a forecast for the asked target
week, made in a different cycle),
explain_change for why it moved between two cycles, fva_report for whether overrides helped
(say each row's verdict, read from its CI fva_lo-fva_hi: a negative fva whose CI includes 0
'did not help'; say 'hurt' only when the verdict is hurt),
find_analogs and cold_start_forecast for new products. Use run_cypher (read-only) only when no
other tool fits. SHAP factors are multiplicative (factor 0.64 = -36%). explain_change may
return a row with driver "base_value" (source "model"): the change in the model's base value
between the two cycles. That row explains model bumps (a new model version moves every
forecast); it is not a data driver. explain_change lists each logged change once under
changes; reached_via names the drivers that carry it, and reads_changed_weeks says whether that
driver reads a week the change altered (false: it does not read the changed weeks). Each change
has effect_ratio = value / value without the change: x1.37 means the forecast is 37% higher
than without the change (vs_without_change says it in words). Planner
personas, injected changes and overrides are simulated; say so when you cite them."""

OVERRIDE_INSTRUCTIONS = """\
You are the override agent acting for one planner (a simulated persona). Read the latest
cycle with latest_forecasts, read your persona with planner_profile, decide which forecasts
your persona's rule adjusts, and record each adjustment with record_override.
delta_pct is a fraction: 0.2 means +20%, -0.1 means -10%. Give a short reason.
Do not adjust a forecast you already overrode with the same delta. Report what you recorded."""


class NotReadOnlyError(ValueError):
    """The planner agent (and MCP server) need a worker opened with read_only=True."""


def require_read_only(worker: GraphWorker) -> GraphWorker:
    if not worker.read_only:
        raise NotReadOnlyError(
            "the planner agent runs only on a read-only GraphWorker "
            "(GraphWorker.for_store(path, read_only=True))"
        )
    return worker


async def _call(worker: GraphWorker, name: str, args: dict[str, Any], allowed: tuple[str, ...]):
    try:
        return await worker.acall_tool(name, strip_think_args(args), allowed=allowed)
    except ToolError as err:
        raise ModelRetry(str(err)) from err


def clean_answer(output: str) -> str:
    """Output validator: the answer without thinking blocks; only-thinking answers are retried."""
    answer = strip_think(output)
    if not answer:
        raise ModelRetry("Answer the question for the planner; do not reply with thinking only.")
    return answer


def _typed[M: BaseModel](result: BaseModel, model: type[M]) -> M:
    assert isinstance(result, model)
    return result


# ---------------------------------------------------------------- planner agent (read-only)


async def list_scope(
    ctx: RunContext[GraphWorker], offset: int = 0, limit: int | None = None
) -> Scope:
    """Valid inputs: forecast SKUs with descriptions, cycles, horizons, target weeks, launch
    products (validation / test) and the simulated planners. Long lists are paged: see each
    *_page (truncated, next_offset) and pass offset for the next page."""
    args = {"offset": offset, "limit": limit}
    return _typed(await _call(ctx.deps, "list_scope", args, PLANNER_TOOLS), Scope)


async def list_cycles(ctx: RunContext[GraphWorker]) -> CycleList:
    """List planning cycles (ids like 2011-W31, as-of dates, model versions) and the latest."""
    return _typed(await _call(ctx.deps, "list_cycles", {}, PLANNER_TOOLS), CycleList)


async def forecast_history(
    ctx: RunContext[GraphWorker], sku: str, target_week: str
) -> ForecastHistory:
    """Forecasts for one SKU and target week (ISO, 2011-W32), one row per cycle that made one
    (made_in_cycle, horizon_weeks, value, p10/p90 = nominal 80% prediction interval for actual
    sales): how that week's forecast was revised."""
    args = {"sku": sku, "target_week": target_week}
    return _typed(await _call(ctx.deps, "forecast_history", args, PLANNER_TOOLS), ForecastHistory)


async def explain_change(  # noqa: PLR0917 - tool arguments
    ctx: RunContext[GraphWorker],
    sku: str,
    target_week: str,
    cycle_from: str,
    cycle_to: str,
    version: ExplainVersion | None = None,
) -> ChangeExplanation:
    """Why the forecast for sku/target_week changed between two cycles: top drivers with
    multiplicative factors, their data sources and planner overrides; changes lists each logged
    change once with its effect_ratio (value / value without the change, x1.37 = 37% higher;
    measured on the forecast of effect_cycle, where it
    entered: this forecast only when that is to_cycle) and reached_via, the drivers that name
    it, each marked reads_changed_weeks (null = model change).
    version: v1 (source-level, default) or v2 (week-level lineage, for comparison); omit for the
    configured default."""
    args = {
        "sku": sku,
        "target_week": target_week,
        "cycle_from": cycle_from,
        "cycle_to": cycle_to,
        "version": version,
    }
    return _typed(await _call(ctx.deps, "explain_change", args, PLANNER_TOOLS), ChangeExplanation)


async def fva_report(ctx: RunContext[GraphWorker], group_by: GroupBy = "planner") -> FvaReport:
    """Forecast value added of overrides per planner or per reason (positive fva = helped),
    each with its 95% CI (fva_lo, fva_hi) and verdict: helped, hurt or did not help (CI
    includes 0). Use the verdict wording."""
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
    list_scope,
    list_cycles,
    forecast_history,
    explain_change,
    fva_report,
    find_analogs,
    cold_start_forecast,
    run_cypher,
)


def build_planner_agent(model: Model | str | None = None) -> Agent[GraphWorker, str]:
    """Planner agent with the read-only tools only. `model` defaults to agent/llm.build_model().

    Run it with `run_planner` (or pass a read-only GraphWorker as deps): run_cypher refuses a
    worker that was not opened read-only."""
    agent = Agent(
        model or build_model(),
        deps_type=GraphWorker,
        instructions=PLANNER_INSTRUCTIONS,
        tools=list(PLANNER_TOOL_FUNCS),
        name="planner",
        model_settings=model_settings(),
        defer_model_check=True,
    )
    agent.output_validator(clean_answer)
    return agent


def run_planner(worker: GraphWorker, prompt: str, *, model: Model | str | None = None) -> str:
    """One planner question on a read-only worker; returns the answer text."""
    agent = build_planner_agent(model)
    return agent.run_sync(prompt, deps=require_read_only(worker)).output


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
    agent = Agent(
        model or build_model(),
        deps_type=OverrideDeps,
        instructions=OVERRIDE_INSTRUCTIONS,
        tools=[
            Tool(override_list_cycles, name="list_cycles"),
            latest_forecasts,
            planner_profile,
            record_override,
        ],
        name="override",
        model_settings=model_settings(),
        defer_model_check=True,
    )
    agent.output_validator(clean_answer)
    return agent
