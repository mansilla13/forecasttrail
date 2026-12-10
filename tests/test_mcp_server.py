"""WP7a: forecasttrail-mcp lists the planner tools and answers from the fixture store."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

from forecasttrail.agent.tools import PLANNER_TOOLS
from forecasttrail.agent.worker import GraphWorker
from forecasttrail.config import ROOT
from forecasttrail.mcp_server import build_server


def test_in_process_server_lists_and_calls(fixture_store_path: Path) -> None:
    async def go() -> None:
        with GraphWorker.for_store(fixture_store_path, read_only=True) as worker:
            async with Client(build_server(worker)) as client:
                names = {t.name for t in (await client.list_tools()).tools}
                assert names == set(PLANNER_TOOLS)
                assert "record_override" not in names
                result = await client.call_tool("list_cycles", {})
                assert not result.is_error
                assert result.structured_content["latest"] == "2011-W31"  # type: ignore[index]
                fva = await client.call_tool("fva_report", {"group_by": "planner"})
                assert not fva.is_error
                report = fva.structured_content
                assert report is not None and "verdict" in report["meaning"]
                for row in report["rows"]:  # each row carries its CI and the verdict from it
                    assert {"fva", "fva_lo", "fva_hi", "verdict"} <= set(row)
                    assert row["fva_lo"] <= row["fva_hi"]
                    assert row["verdict"] in {"helped", "hurt", "did not help (CI includes 0)"}
                bad = await client.call_tool("run_cypher", {"query": "MATCH (n) DELETE n"})
                assert bad.is_error and "write clause DELETE" in bad.content[0].text  # type: ignore[union-attr]

    asyncio.run(go())


def test_stdio_server_against_fixture_store(fixture_store_path: Path) -> None:
    """The real entry point (python -m forecasttrail.mcp_server) over stdio, as Claude runs it."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "forecasttrail.mcp_server", "--store", str(fixture_store_path)],
        cwd=str(ROOT),
    )

    async def go() -> None:
        async with Client(params) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            assert names == set(PLANNER_TOOLS)
            result = await client.call_tool(
                "explain_change",
                {
                    "sku": "85123A",
                    "target_week": "2011-W32",
                    "cycle_from": "2011-W30",
                    "cycle_to": "2011-W31",
                },
            )
            assert not result.is_error
            assert result.structured_content["drivers"][0]["driver"] == "price"  # type: ignore[index]

    asyncio.run(go())
