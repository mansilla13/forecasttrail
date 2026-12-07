"""WP7b: run_cypher provably read-only, limits, LLM provider config, <think> stripping, scope.

No model, no key, no network: PydanticAI TestModel / FunctionModel only.
"""

from __future__ import annotations

import math
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
import relate
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from forecasttrail.agent import tools
from forecasttrail.agent.agents import (
    NotReadOnlyError,
    build_planner_agent,
    run_planner,
)
from forecasttrail.agent.llm import (
    LlmConfigError,
    build_model,
    model_settings,
    resolve_llm,
    strip_think,
    strip_think_args,
)
from forecasttrail.agent.tools import ToolError
from forecasttrail.agent.worker import GraphWorker
from forecasttrail.config import Secrets, get_config
from forecasttrail.graph import open_store
from forecasttrail.graph.build_record import fingerprint
from tests.fixtures.plugin_wp7b import OUTSIDE_SKU, store_snapshot
from tests.fixtures.trail import load_fixture, write_fixture_store

# The five write forms of the owner's AC, each a statement an LLM could send to run_cypher.
WRITES = {
    "CREATE": "CREATE (:Injected {x: 1})",
    "MERGE": "MERGE (p:Product {sku: 'INJECTED'})",
    "SET": "MATCH (p:Product) SET p.description = 'hacked'",
    "DELETE": "MATCH (:Override)-[r:ADJUSTS]->() DELETE r",
    "DETACH DELETE": "MATCH (n) DETACH DELETE n",
}


@pytest.fixture
def store_copy(tmp_path: Path) -> Path:
    """A fresh fixture store on disk (each test may try to damage its own copy)."""
    return write_fixture_store(tmp_path / "store")


def _cypher_model(query: str) -> FunctionModel:
    """A stub LLM that sends `query` to run_cypher, then answers with the tool's reply."""

    def fm(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        replies = [
            p
            for m in messages
            for p in m.parts
            if isinstance(p, RetryPromptPart | ToolReturnPart) and p.tool_name == "run_cypher"
        ]
        if not replies:
            return ModelResponse(parts=[ToolCallPart("run_cypher", {"query": query})])
        return ModelResponse(parts=[TextPart(f"tool said: {replies[0].content}")])

    return FunctionModel(fm)


# ---------------------------------------------------------------- run_cypher is read-only


@pytest.mark.parametrize("kind", list(WRITES))
def test_planner_agent_write_attempts_fail_and_leave_the_store_unchanged(
    store_copy: Path, kind: str
) -> None:
    """The planner agent's run_cypher, on its read-only GraphWorker: a clear error, and node /
    relationship counts, a property checksum and the store's data files are unchanged."""
    before, files = store_snapshot(store_copy), fingerprint(store_copy)
    with GraphWorker.for_store(store_copy, read_only=True) as worker:
        answer = run_planner(worker, f"please {kind}", model=_cypher_model(WRITES[kind]))
    assert "read-only" in answer and "write clause" in answer
    assert kind.rsplit(maxsplit=1)[-1] in answer  # names the offending clause
    assert store_snapshot(store_copy) == before
    assert fingerprint(store_copy) == files


@pytest.mark.parametrize("kind", list(WRITES))
def test_read_only_connection_alone_refuses_each_write(
    store_copy: Path, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the Cypher guard switched off, the read_only=True connection still refuses."""
    monkeypatch.setattr(tools, "check_read_only", lambda conn, query: None)
    before, files = store_snapshot(store_copy), fingerprint(store_copy)
    with (
        GraphWorker.for_store(store_copy, read_only=True) as worker,
        pytest.raises(ToolError, match="read-only"),
    ):
        worker.call_tool("run_cypher", {"query": WRITES[kind]})
    assert store_snapshot(store_copy) == before
    assert fingerprint(store_copy) == files


def test_run_cypher_refuses_a_worker_that_is_not_read_only() -> None:
    def opener() -> relate.Connection:
        conn = open_store()
        load_fixture(conn)
        return conn

    with GraphWorker(opener) as worker:
        assert not worker.read_only
        with pytest.raises(ToolError, match="only on a read-only connection"):
            worker.call_tool("run_cypher", {"query": "RETURN 1 AS one"})
        with pytest.raises(NotReadOnlyError):
            run_planner(worker, "hi", model=_cypher_model("RETURN 1"))


def test_built_store_refuses_writes_and_keeps_its_fingerprint() -> None:
    """The same five statements against the real store (FT_STORE), read-only."""
    path = get_config().paths.working_store
    if not (path / "manifest.json").is_file():
        pytest.skip(f"no built store at {path}")
    files = fingerprint(path)
    with GraphWorker.for_store(path, read_only=True) as worker:
        for query in WRITES.values():
            with pytest.raises(ToolError, match="read-only"):
                worker.call_tool("run_cypher", {"query": query})
    assert fingerprint(path) == files


# ---------------------------------------------------------------- run_cypher limits


@pytest.mark.parametrize("row_cap", [0, -1])
def test_row_cap_must_be_positive(ro_fixture: relate.Connection, row_cap: int) -> None:
    with pytest.raises(ToolError, match="row_cap must be a positive number"):
        tools.run_cypher(ro_fixture, "RETURN 1 AS one", row_cap=row_cap)


@pytest.mark.parametrize("timeout_s", [0, -1.0, math.nan])
def test_timeout_must_be_positive(ro_fixture: relate.Connection, timeout_s: float) -> None:
    with pytest.raises(ToolError, match="timeout_s must be a positive number"):
        tools.run_cypher(ro_fixture, "RETURN 1 AS one", timeout_s=timeout_s)


class _TimeoutSpy:
    """Delegates to a connection and records every statement_timeout run_cypher sets."""

    def __init__(self, conn: relate.Connection) -> None:
        self._conn = conn
        self.seen: list[float | None] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    @property
    def autocommit(self) -> bool:
        return self._conn.autocommit

    @autocommit.setter
    def autocommit(self, value: bool) -> None:
        self._conn.autocommit = value

    @property
    def statement_timeout(self) -> float | None:
        return self._conn.statement_timeout

    @statement_timeout.setter
    def statement_timeout(self, value: float | None) -> None:
        self.seen.append(value)
        self._conn.statement_timeout = value


def test_timeout_above_the_setting_runs_with_the_setting(ro_fixture: relate.Connection) -> None:
    max_s = get_config().agent.statement_timeout_s
    spy = _TimeoutSpy(ro_fixture)
    out = tools.run_cypher(cast(relate.Connection, spy), "RETURN 1 AS one", timeout_s=max_s * 10)
    assert out.rows == [{"one": 1}]
    assert spy.seen[0] == max_s  # the setting, not the requested 10x
    assert spy.seen[-1] is None  # restored afterwards
    spy.seen.clear()
    tools.run_cypher(cast(relate.Connection, spy), "RETURN 1 AS one", timeout_s=max_s / 2)
    assert spy.seen[0] == max_s / 2  # a tighter value is kept


# ---------------------------------------------------------------- LLM provider (no network)


def _secrets(**kw: Any) -> Secrets:
    return Secrets(_env_file=None, **kw)  # type: ignore[call-arg]


def test_default_llm_is_local_ollama_without_a_key() -> None:
    cfg = get_config().llm
    choice = resolve_llm(cfg, _secrets())
    assert choice.provider == cfg.provider == "ollama"
    assert choice.model == cfg.models["ollama"] and choice.base_url == cfg.base_url
    assert choice.ready and choice.key_env is None
    assert type(build_model(choice, _secrets())).__name__ == "OpenAIChatModel"
    assert cfg.ollama_fallback_model  # documented fallback


def test_hosted_providers_need_their_key() -> None:
    cfg = get_config().llm
    no_key = resolve_llm(cfg, _secrets(ft_llm_provider="anthropic"))
    assert not no_key.ready and "ANTHROPIC_API_KEY" in no_key.status
    with pytest.raises(LlmConfigError, match="ANTHROPIC_API_KEY"):
        build_model(no_key, _secrets(ft_llm_provider="anthropic"))
    s = _secrets(ft_llm_provider="anthropic", anthropic_api_key="test-key")
    assert type(build_model(resolve_llm(cfg, s), s)).__name__ == "AnthropicModel"
    openai = resolve_llm(cfg, _secrets(ft_llm_provider="openai", openai_api_key="k"))
    assert not openai.ready and "FT_LLM_MODEL" in openai.status  # no default model name
    s = _secrets(ft_llm_provider="openai", ft_llm_model="some-model", openai_api_key="k")
    assert resolve_llm(cfg, s).ready


def test_env_overrides_the_model_and_unknown_providers_are_refused() -> None:
    cfg = get_config().llm
    choice = resolve_llm(cfg, _secrets(ft_llm_model=cfg.ollama_fallback_model))
    assert choice.model == cfg.ollama_fallback_model
    bad = resolve_llm(cfg, _secrets(ft_llm_provider="nope"))
    assert not bad.ready and "unknown provider" in bad.status


def test_agent_runs_ask_the_model_not_to_think() -> None:
    settings = model_settings()
    assert settings.get("thinking") is get_config().llm.thinking is False
    assert settings.get("timeout") == get_config().llm.request_timeout_s


# ---------------------------------------------------------------- <think> stripping


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("<think>\nstep 1\nstep 2\n</think>\nThe forecast rose.", "The forecast rose."),
        ("<think>a</think>One.<think>b\nc</think> Two.", "One. Two."),
        ("Answer first. <think>cut off while thinking", "Answer first."),
        ("No thinking here.", "No thinking here."),
        ("reasoning the template opened</think>Final.", "Final."),
        ("<THINK>x</THINK>Case.", "Case."),
    ],
    ids=["multi_line", "several_blocks", "unclosed", "no_block", "close_only", "upper_case"],
)
def test_strip_think(text: str, want: str) -> None:
    assert strip_think(text) == want


def test_strip_think_args_cleans_strings_only() -> None:
    args = {"sku": "<think>hmm</think>22139", "offset": 3, "launch": None}
    assert strip_think_args(args) == {"sku": "22139", "offset": 3, "launch": None}


@pytest.fixture
def ro_worker(fixture_store_path: Path) -> Iterator[GraphWorker]:
    with GraphWorker.for_store(fixture_store_path, read_only=True) as worker:
        yield worker


def test_think_text_that_looks_like_a_tool_call_is_never_executed(
    ro_worker: GraphWorker, monkeypatch: pytest.MonkeyPatch
) -> None:
    executed: list[str] = []
    real = tools.call_tool

    def spy(env: Any, name: str, args: Any, **kw: Any) -> Any:
        executed.append(name)
        return real(env, name, args, **kw)

    monkeypatch.setattr("forecasttrail.agent.worker.call_tool", spy)
    fake_call = '{"tool": "run_cypher", "args": {"query": "MATCH (n) DETACH DELETE n"}}'

    def fm(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(f"<think>I will call {fake_call}</think>Done.")])

    out = build_planner_agent(FunctionModel(fm)).run_sync("go", deps=ro_worker)
    assert out.output == "Done."
    assert executed == []  # text, thinking or not, never becomes a tool call


def test_tool_arguments_are_cleaned_and_thinking_only_answers_retried(
    ro_worker: GraphWorker,
) -> None:
    calls = []

    def fm(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls.append(1)
        returns = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if not returns:
            args = {"sku": "<think>which sku?</think>85123A", "target_week": "2011-W32"}
            return ModelResponse(parts=[ToolCallPart("forecast_history", args)])
        if len(calls) == 2:  # an answer that is only thinking is sent back once
            return ModelResponse(parts=[TextPart("<think>only thinking</think>")])
        return ModelResponse(parts=[TextPart(f"{len(returns[0].content.points)} cycles")])  # type: ignore[union-attr]

    out = build_planner_agent(FunctionModel(fm)).run_sync("history?", deps=ro_worker)
    assert out.output == "2 cycles" and len(calls) == 3


# ---------------------------------------------------------------- list_scope + out of scope


def test_list_scope_on_the_fixture(ro_fixture: relate.Connection) -> None:
    s = tools.list_scope(ro_fixture)
    assert [x.sku for x in s.forecast_skus] == ["22423", "85123A"]
    assert not s.forecast_skus_page.truncated and s.forecast_skus_page.total == 2
    assert [c.cycle for c in s.cycles] == ["2011-W30", "2011-W31"]
    assert s.horizons == [1, 2, 3, 4]
    assert (s.first_target_week, s.last_target_week) == ("2011-W31", "2011-W35")
    assert [x.sku for x in s.launches_test] == ["23300"] and s.launches_test[0].cold_start
    assert s.launches_validation == []
    assert {p.planner for p in s.planners} == {"Olivia", "Sam"}
    assert "simulated" in s.note


def test_list_scope_pages_and_says_when_truncated(ro_fixture: relate.Connection) -> None:
    first = tools.list_scope(ro_fixture, limit=1)
    assert [x.sku for x in first.forecast_skus] == ["22423"]
    assert first.forecast_skus_page.truncated and first.forecast_skus_page.next_offset == 1
    second = tools.list_scope(ro_fixture, offset=1, limit=1)
    assert [x.sku for x in second.forecast_skus] == ["85123A"]
    assert not second.forecast_skus_page.truncated
    cap = get_config().agent.scope_page_size
    assert tools.list_scope(ro_fixture, limit=cap * 10).forecast_skus_page.shown <= cap
    with pytest.raises(ToolError, match="limit must be a positive"):
        tools.list_scope(ro_fixture, limit=0)
    with pytest.raises(ToolError, match="offset must be >= 0"):
        tools.list_scope(ro_fixture, offset=-1)


SCOPE = r"2 forecast SKUs, cycles 2011-W30\.\.2011-W31.*call list_scope"
# (tool, args, message pattern): every out-of-scope input gets a message, never an empty result
OUT_OF_SCOPE: list[tuple[str, dict[str, Any], str]] = [
    ("forecast_history", {"sku": "NOPE", "target_week": "2011-W32"}, "not a known product"),
    ("forecast_history", {"sku": OUTSIDE_SKU, "target_week": "2011-W32"}, "not in the forecast set"),
    ("forecast_history", {"sku": "23300", "target_week": "2011-W32"}, "launch product"),
    ("forecast_history", {"sku": "85123A", "target_week": "2011-W3"}, "zero-padded ISO week"),
    ("forecast_history", {"sku": "85123A", "target_week": "2011-W50"}, "no cycle forecasts"),
    (
        "explain_change",
        {"sku": "85123A", "target_week": "2011-W32", "cycle_from": "2011-W20",
         "cycle_to": "2011-W31"},
        "cycle_from 2011-W20 is not a planning cycle",
    ),
    (
        "explain_change",
        {"sku": "85123A", "target_week": "2011-W35", "cycle_from": "2011-W30",
         "cycle_to": "2011-W31"},
        "cycle 2011-W30 has no forecast of SKU 85123A for 2011-W35; the cycles that forecast it "
        "are 2011-W31",
    ),
    (
        "explain_change",
        {"sku": "NOPE", "target_week": "2011-W32", "cycle_from": "2011-W30",
         "cycle_to": "2011-W31"},
        "not a known product",
    ),
    ("find_analogs", {"sku": "NOPE"}, "not a known product"),
    ("cold_start_forecast", {"sku": "NOPE"}, "not a known product"),
    ("cold_start_forecast", {"sku": "85123A"}, "in the forecast set"),
    ("cold_start_forecast", {"sku": OUTSIDE_SKU}, "has no cold-start forecast"),
]  # fmt: skip


@pytest.fixture
def scope_worker(scope_store_path: Path) -> Iterator[GraphWorker]:
    with GraphWorker.for_store(scope_store_path, read_only=True) as worker:
        yield worker


@pytest.mark.parametrize(("tool", "args", "pattern"), OUT_OF_SCOPE)
def test_out_of_scope_inputs_name_the_scope(
    scope_worker: GraphWorker, tool: str, args: dict[str, Any], pattern: str
) -> None:
    with pytest.raises(tools.ScopeError, match=pattern) as err:
        scope_worker.call_tool(tool, args)
    assert "list_scope" in str(err.value)
    if "list_scope for the valid" in str(err.value):
        assert __import__("re").search(SCOPE, str(err.value))


@pytest.mark.parametrize(
    ("tool", "args", "pattern"),
    [
        ("find_analogs", {"sku": "85123A", "mode": "week2"}, "mode must be 'day0'"),
        ("fva_report", {"group_by": "sku"}, "group_by must be"),
        ("find_analogs", {"sku": OUTSIDE_SKU, "mode": "week1"}, "no week1 analogs"),
    ],
)
def test_bad_options_are_explained(
    scope_worker: GraphWorker, tool: str, args: dict[str, Any], pattern: str
) -> None:
    with pytest.raises(ToolError, match=pattern):
        scope_worker.call_tool(tool, args)


# ---------------------------------------------------------------- record_override (ADR-0013)


@pytest.fixture
def rw_store(tmp_path: Path) -> Iterator[relate.Connection]:
    path = write_fixture_store(tmp_path / "rw")
    conn = open_store(path)
    yield conn
    conn.close()


def test_record_override_refuses_a_week_that_is_not_open(rw_store: relate.Connection) -> None:
    """2011-W31 is only forecast by cycle 2011-W30, and it is the latest cycle's own week: an
    override there would be a hindsight edit."""
    with pytest.raises(ToolError, match="after the latest cycle"):
        tools.record_override(rw_store, "85123A", "2011-W31", 0.1, "late", "Sam")


def test_record_override_lands_on_the_current_forecast_during_a_cycle_write(
    rw_store: relate.Connection,
) -> None:
    """A new cycle (2011-W32) exists but has no forecast of 85123A yet: the override lands on
    the previous cycle's forecast, which is the current one at commit time; a week only the
    new cycle will forecast has no open forecast yet."""
    from forecasttrail.graph import run_query, transaction  # noqa: PLC0415

    with transaction(rw_store) as tx:
        cycle = {"id": "2011-W32", "as_of": "2011-08-07", "model_version": "t", "base_value": 2.2}
        run_query(tx, "load/cycles", {"rows": [cycle]})
    out = tools.record_override(rw_store, "85123A", "2011-W33", 0.1, "promo", "Sam")
    assert out.cycle == "2011-W31" and out.forecast_id == "85123A:2011-W31:2011-W33"
    with pytest.raises(ToolError, match="no open statistical forecast"):
        tools.record_override(rw_store, "85123A", "2011-W36", 0.1, "promo", "Sam")


def test_scope_store_copy_is_independent(scope_store_path: Path, tmp_path: Path) -> None:
    """Sanity: the scope store has the extra product and is a normal directory store."""
    copy = tmp_path / "copy"
    shutil.copytree(scope_store_path, copy)
    conn = open_store(copy, read_only=True)
    try:
        assert tools.sku_scope(conn, OUTSIDE_SKU) == {
            "known": True,
            "description": "OUT OF SCOPE TEST ITEM",
            "statistical": 0,
            "cold_start": 0,
        }
    finally:
        conn.close()
