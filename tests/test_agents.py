"""WP7a: PydanticAI wiring with TestModel / FunctionModel (no API key, no network)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel

from forecasttrail.agent.agents import (
    OverrideDeps,
    build_override_agent,
    build_planner_agent,
    model_id,
)
from forecasttrail.agent.tools import PLANNER_TOOLS, ChangeExplanation, OverrideRecord
from forecasttrail.agent.worker import GraphWorker
from forecasttrail.config import Secrets
from forecasttrail.graph import open_store
from tests.fixtures.trail import load_fixture


@pytest.fixture
def ro_worker(fixture_store_path: Path) -> Iterator[GraphWorker]:
    with GraphWorker.for_store(fixture_store_path, read_only=True) as worker:
        yield worker


@pytest.fixture
def rw_worker() -> Iterator[GraphWorker]:
    def opener():  # runs on the worker thread: the connection never leaves it
        conn = open_store()
        load_fixture(conn)
        return conn

    with GraphWorker(opener) as worker:
        yield worker


def _tool_names(agent: Agent[Any, str]) -> set[str]:
    seen: list[set[str]] = []

    def fm(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append({t.name for t in info.function_tools})
        return ModelResponse(parts=[TextPart("ok")])

    agent.run_sync("which tools?", model=FunctionModel(fm), deps=None)  # type: ignore[arg-type]
    return seen[0]


def test_planner_agent_has_read_tools_only() -> None:
    names = _tool_names(build_planner_agent(TestModel()))
    assert names == set(PLANNER_TOOLS)
    assert "record_override" not in names


def test_override_agent_tools() -> None:
    names = _tool_names(build_override_agent(TestModel()))
    assert names == {"list_cycles", "latest_forecasts", "planner_profile", "record_override"}


def test_model_id_comes_from_secrets() -> None:
    s = Secrets(ft_llm_provider="openai", ft_llm_model="gpt-x", ft_llm_batch_model="gpt-y")
    assert model_id(s) == "openai:gpt-x"
    assert model_id(s, batch=True) == "openai:gpt-y"
    build_planner_agent()  # default model from Secrets; no key needed until a run


def test_testmodel_calls_list_cycles_on_the_worker(ro_worker: GraphWorker) -> None:
    agent = build_planner_agent(TestModel(call_tools=["list_cycles"]))
    result = agent.run_sync("Which cycles exist?", deps=ro_worker)
    assert "2011-W31" in result.output


def test_function_model_routes_explain_change(ro_worker: GraphWorker) -> None:
    def fm(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        returns = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if not returns:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "explain_change",
                        {
                            "sku": "85123A",
                            "target_week": "2011-W32",
                            "cycle_from": "2011-W30",
                            "cycle_to": "2011-W31",
                        },
                    )
                ]
            )
        content = returns[0].content
        assert isinstance(content, ChangeExplanation)
        top = content.drivers[0]
        return ModelResponse(parts=[TextPart(f"{top.driver} x{top.factor:.2f} ({top.source})")])

    out = build_planner_agent(FunctionModel(fm)).run_sync("Why did 85123A drop?", deps=ro_worker)
    assert out.output == "price x0.64 (price_list)"


def test_rejected_cypher_goes_back_to_the_model(ro_worker: GraphWorker) -> None:
    def fm(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        retries = [
            p
            for m in messages
            for p in m.parts
            if isinstance(p, RetryPromptPart)
            or (isinstance(p, ToolReturnPart) and p.outcome == "retried")
        ]
        if not retries:
            return ModelResponse(
                parts=[ToolCallPart("run_cypher", {"query": "MATCH (n) DETACH DELETE n"})]
            )
        return ModelResponse(parts=[TextPart(str(retries[0].content))])

    out = build_planner_agent(FunctionModel(fm)).run_sync("delete it all", deps=ro_worker)
    assert "write clause DETACH" in out.output
    counts = ro_worker.call_tool("run_cypher", {"query": "MATCH (n) RETURN count(n) AS n"})
    assert counts.model_dump()["rows"][0]["n"] > 0


def test_override_agent_records_for_its_own_planner(rw_worker: GraphWorker) -> None:
    def fm(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        returns = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if not returns:
            return ModelResponse(parts=[ToolCallPart("latest_forecasts", {})])
        if len(returns) == 1:
            first = returns[0].content.forecasts[0]  # type: ignore[union-attr]
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "record_override",
                        {
                            "sku": first.sku,
                            "target_week": first.target_week,
                            "delta_pct": -0.1,
                            "reason": "stock risk",
                        },
                    )
                ]
            )
        rec = returns[1].content
        assert isinstance(rec, OverrideRecord)
        return ModelResponse(parts=[TextPart(rec.override_id)])

    deps = OverrideDeps(worker=rw_worker, planner="Sam")
    out = build_override_agent(FunctionModel(fm)).run_sync("apply your rule", deps=deps)
    assert out.output == "ovr:Sam:22423:2011-W31:2011-W32"
    latest = rw_worker.call_tool(
        "latest_forecasts", {"planner": "Sam"}, allowed=("latest_forecasts",)
    )
    assert latest.model_dump()["forecasts"][0]["override_delta_pct"] == -0.1
