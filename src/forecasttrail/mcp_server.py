"""`forecasttrail-mcp`: an MCP server exposing the read-only planner tools (WP7).

    uv run forecasttrail-mcp [--store PATH]          # stdio transport (console script)
    claude mcp add forecasttrail -- uv run forecasttrail-mcp     # Claude Code, from the repo

The primary AI-agent path: the MCP client (Claude Code, Claude Desktop) is the LLM, this server
only runs named Cypher queries, so it needs no key. The store opens read-only on one GraphWorker
thread (Relate connections are thread-affine); every tool call runs there, and run_cypher only
runs on a read-only worker. Default store: FT_MCP_STORE, else the committed .rl store, else the
working store (FT_STORE).
record_override is not exposed: the domain server is for planners asking questions.
(mcp>=2 renamed FastMCP to MCPServer; this is the FastMCP-style server from the design doc.)
"""

from __future__ import annotations

import argparse
import os
from datetime import date
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as MCPToolError
from mcp.types import ToolAnnotations

from forecasttrail.agent.agents import PLANNER_INSTRUCTIONS, require_read_only
from forecasttrail.agent.tools import (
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
    Scope,
    ToolError,
)
from forecasttrail.agent.worker import GraphWorker
from forecasttrail.config import get_config

SERVER_NAME = "forecasttrail-mcp"
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)


def build_server(worker: GraphWorker) -> MCPServer:
    """MCP server whose tools run on `worker` (one read-only connection, one thread)."""
    require_read_only(worker)
    server = MCPServer(
        SERVER_NAME, title="ForecastTrail planning graph", instructions=PLANNER_INSTRUCTIONS
    )

    async def call(name: str, args: dict[str, Any]) -> Any:
        try:
            return await worker.acall_tool(name, args)
        except ToolError as err:  # deliberate (bad argument, rejected Cypher): show the client
            raise MCPToolError(str(err)) from err

    @server.tool(title="List the valid inputs (scope)", annotations=READ_ONLY)
    async def list_scope(offset: int = 0, limit: int | None = None) -> Scope:
        """What you can ask about: the forecast SKUs with descriptions, the planning cycles,
        horizons and target weeks, the launch products (validation and test windows) and the
        simulated planners. Call this first. Long lists are paged: each *_page says whether it
        is truncated and gives next_offset for the next call."""
        return await call("list_scope", {"offset": offset, "limit": limit})

    @server.tool(title="List planning cycles", annotations=READ_ONLY)
    async def list_cycles() -> CycleList:
        """List the weekly planning cycles (ids like 2011-W31), their as-of dates and model
        versions, and the latest cycle. Start here to find valid cycle ids."""
        return await call("list_cycles", {})

    @server.tool(title="Forecast history", annotations=READ_ONLY)
    async def forecast_history(sku: str, target_week: str) -> ForecastHistory:
        """How the forecast for one product (sku, e.g. 22139) and target week (ISO week, e.g.
        2011-W40) was revised from cycle to cycle. Every row is a forecast for that target week,
        made in planning cycle made_in_cycle, horizon_weeks ahead (value with p10/p90, a nominal
        80% prediction interval for actual sales, not a confidence interval), newest cycle first;
        `meaning` says the same in one line."""
        return await call("forecast_history", {"sku": sku, "target_week": target_week})

    @server.tool(title="Explain a forecast change", annotations=READ_ONLY)
    async def explain_change(
        sku: str,
        target_week: str,
        cycle_from: str,
        cycle_to: str,
        version: ExplainVersion | None = None,
    ) -> ChangeExplanation:
        """Why the forecast for a product and target week changed between two cycles: the top
        drivers as multiplicative factors (1.14 = +14%), each with its data source and planner
        overrides. A 'base_value' row (source 'model') is the change in the model itself, e.g. a
        model version bump. changes lists each logged (simulated) change once: effect_ratio
        = value / value without the change (1.37 means the forecast is 37% higher than
        without the change; null = none measurable) and its text vs_without_change, measured
        on the forecast of effect_cycle, where the change entered (this forecast only when
        that is to_cycle; joint_with > 0: joint with other changes of that cycle),
        and reached_via, the drivers that name it (readers first), each with its factor and
        reads_changed_weeks (true: the driver reads a week the change altered; false: it does
        not read the changed weeks; null: a model change, no weeks). version: 'v1'
        (source-level explainer, the default) or 'v2' (week-level lineage, for comparison);
        omit it for the configured default."""
        return await call(
            "explain_change",
            {
                "sku": sku,
                "target_week": target_week,
                "cycle_from": cycle_from,
                "cycle_to": cycle_to,
                "version": version,
            },
        )

    @server.tool(title="Override value added (FVA)", annotations=READ_ONLY)
    async def fva_report(group_by: GroupBy = "planner") -> FvaReport:
        """Did planner overrides make forecasts better? Forecast value added per planner or per
        override reason: MAE of the model minus MAE after the override (positive = helped).
        Each row has its 95% bootstrap CI over the overrides (fva_lo, fva_hi) and a verdict
        from it: 'helped' (fva_lo > 0), 'hurt' (fva_hi < 0), otherwise 'did not help (CI
        includes 0)'. Use the verdict's words: a negative fva whose CI includes 0 did not
        help; it is not shown to hurt. The planners are simulated personas."""
        return await call("fva_report", {"group_by": group_by})

    @server.tool(title="Find analog products", annotations=READ_ONLY)
    async def find_analogs(
        sku: str | None = None,
        description: str | None = None,
        mode: AnalogMode = "day0",
        launch: date | None = None,
    ) -> AnalogResult:
        """Existing products that resemble a new one, ranked. Give a sku with mode 'day0'
        (description similarity, shared themes, price) or 'week1' (shared first-week customers),
        or a free-text description (day0 only; the first text search downloads a small
        embedding model)."""
        return await call(
            "find_analogs", {"sku": sku, "description": description, "mode": mode, "launch": launch}
        )

    @server.tool(title="Cold-start forecast", annotations=READ_ONLY)
    async def cold_start_forecast(sku: str) -> ColdStartForecast:
        """The 8-week launch forecast of a new product (weeks since launch, with p10/p90, a
        nominal 80% prediction interval for actual sales) and the analog products and weights
        it was built from."""
        return await call("cold_start_forecast", {"sku": sku})

    @server.tool(title="Run a read-only Cypher query", annotations=READ_ONLY)
    async def run_cypher(query: str) -> CypherResult:
        """Escape hatch for questions the other tools do not cover: one read-only Cypher query
        on the planning graph. Writes are rejected; results are capped at the row limit and
        the query times out after a few seconds."""
        return await call("run_cypher", {"query": query})

    return server


def default_store() -> Path:
    """FT_MCP_STORE, else the committed .rl, else the working store (FT_STORE) if it exists."""
    env = os.environ.get("FT_MCP_STORE", "").strip()
    if env:
        return Path(env)
    paths = get_config().paths
    if not paths.committed_store.exists() and paths.working_store.exists():
        return paths.working_store
    return paths.committed_store


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog=SERVER_NAME, description=__doc__)
    parser.add_argument("--store", type=Path, default=None, help="store path (read-only)")
    args = parser.parse_args(argv)
    store: Path = args.store or default_store()
    if not store.exists():
        parser.error(f"store not found: {store}")
    with GraphWorker.for_store(store, read_only=True) as worker:
        build_server(worker).run("stdio")


if __name__ == "__main__":
    main()
