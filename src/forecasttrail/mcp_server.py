"""`forecasttrail-mcp`: an MCP server exposing the read-only planner tools (WP7).

    uv run python -m forecasttrail.mcp_server [--store PATH]    # stdio transport

The store opens read-only on one GraphWorker thread (Relate connections are thread-affine);
every tool call runs there. Default store: FT_MCP_STORE, else the committed .rl store.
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

from forecasttrail.agent.agents import PLANNER_INSTRUCTIONS
from forecasttrail.agent.tools import (
    AnalogMode,
    AnalogResult,
    ChangeExplanation,
    ColdStartForecast,
    CycleList,
    CypherResult,
    ForecastHistory,
    FvaReport,
    GroupBy,
    ToolError,
)
from forecasttrail.agent.worker import GraphWorker
from forecasttrail.config import get_config

SERVER_NAME = "forecasttrail-mcp"
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)


def build_server(worker: GraphWorker) -> MCPServer:
    """MCP server whose tools run on `worker` (one connection, one thread)."""
    server = MCPServer(SERVER_NAME, instructions=PLANNER_INSTRUCTIONS)

    async def call(name: str, args: dict[str, Any]) -> Any:
        try:
            return await worker.acall_tool(name, args)
        except ToolError as err:  # deliberate (bad argument, rejected Cypher): show the client
            raise MCPToolError(str(err)) from err

    @server.tool(annotations=READ_ONLY)
    async def list_cycles() -> CycleList:
        """List planning cycles (ids like 2011-W31, as-of dates, model versions) and the latest."""
        return await call("list_cycles", {})

    @server.tool(annotations=READ_ONLY)
    async def forecast_history(sku: str, target_week: str) -> ForecastHistory:
        """Forecast value (and p10/p90) per cycle for one SKU and target week (ISO, 2011-W32)."""
        return await call("forecast_history", {"sku": sku, "target_week": target_week})

    @server.tool(annotations=READ_ONLY)
    async def explain_change(
        sku: str, target_week: str, cycle_from: str, cycle_to: str
    ) -> ChangeExplanation:
        """Why a forecast changed between two cycles: top drivers (multiplicative factors),
        sources, logged changes and planner overrides."""
        return await call(
            "explain_change",
            {
                "sku": sku,
                "target_week": target_week,
                "cycle_from": cycle_from,
                "cycle_to": cycle_to,
            },
        )

    @server.tool(annotations=READ_ONLY)
    async def fva_report(group_by: GroupBy = "planner") -> FvaReport:
        """Forecast value added of overrides per planner or per reason (positive = helped)."""
        return await call("fva_report", {"group_by": group_by})

    @server.tool(annotations=READ_ONLY)
    async def find_analogs(
        sku: str | None = None,
        description: str | None = None,
        mode: AnalogMode = "day0",
        launch: date | None = None,
    ) -> AnalogResult:
        """Analog products for a launch, by sku (day0 or week1) or free-text description."""
        return await call(
            "find_analogs", {"sku": sku, "description": description, "mode": mode, "launch": launch}
        )

    @server.tool(annotations=READ_ONLY)
    async def cold_start_forecast(sku: str) -> ColdStartForecast:
        """Cold-start curve (weeks since launch) of a new product and its analog weights."""
        return await call("cold_start_forecast", {"sku": sku})

    @server.tool(annotations=READ_ONLY)
    async def run_cypher(query: str) -> CypherResult:
        """One read-only Cypher query (writes rejected, row cap, statement timeout)."""
        return await call("run_cypher", {"query": query})

    return server


def default_store() -> Path:
    env = os.environ.get("FT_MCP_STORE", "").strip()
    return Path(env) if env else get_config().paths.committed_store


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
