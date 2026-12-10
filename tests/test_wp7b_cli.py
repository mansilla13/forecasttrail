"""WP7b: `ft demo` (no LLM), the tool commands, the MCP server and its config snippets,
`ft agent-smoke` (stubbed model), `ft writers` pieces. No model, no key, no network."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest
from mcp import Client, StdioServerParameters
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from rich.console import Console

from forecasttrail.agent import demo as demo_mod
from forecasttrail.agent.agents import NotReadOnlyError
from forecasttrail.agent.ask import SmokeCall, endpoint_problem, missing_claim, run_smoke
from forecasttrail.agent.llm import LlmChoice
from forecasttrail.agent.serve import free_port
from forecasttrail.agent.tools import PLANNER_TOOLS
from forecasttrail.agent.worker import GraphWorker
from forecasttrail.agent.writers import WritersError, WritersPlan, copy_store, scratch_path
from forecasttrail.cli import app
from forecasttrail.config import ROOT, DemoCfg, get_config
from forecasttrail.graph import open_store
from forecasttrail.mcp_server import build_server
from tests.fixtures.cli import invoke, strip_ansi
from tests.fixtures.plugin_wp7b import OUTSIDE_SKU
from tests.fixtures.trail import MOVED_EFFECT, load_fixture

FIXTURE_PICKS = DemoCfg(
    sku="85123A",
    week="2011-W32",
    cycle_from="2011-W30",
    cycle_to="2011-W31",
    cold_start_sku="23300",
)


@pytest.fixture
def ro_worker(fixture_store_path: Path) -> Iterator[GraphWorker]:
    with GraphWorker.for_store(fixture_store_path, read_only=True) as worker:
        yield worker


# ---------------------------------------------------------------- ft demo


def test_demo_answers_from_the_tools(
    ro_worker: GraphWorker, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = Console(record=True, width=200)
    monkeypatch.setattr(demo_mod, "console", out)
    demo_mod.run_demo(ro_worker, FIXTURE_PICKS)
    text = out.export_text()
    head = "Why did the forecast for SKU 85123A, target week 2011-W32 change from the one made in"
    assert head in text
    assert "made in cycle" in text and "horizon (weeks)" in text  # history table headers
    assert "price -36.2% (data source: price_list)" in text  # factor 0.638 (fixture)
    assert "simulated" in text.lower()  # changes, overrides and planners
    assert "FVA by planner" in text and "Olivia" in text
    assert "Cold-start forecast for new SKU 23300" in text and "85123A" in text


def test_demo_picks_come_from_settings() -> None:
    picks = get_config().demo
    assert (picks.sku, picks.week, picks.cycle_from, picks.cycle_to) == (
        "22139",
        "2011-W40",
        "2011-W36",
        "2011-W37",
    )


def test_demo_needs_no_llm_and_no_embedding_model(fixture_store_path: Path) -> None:
    """In a fresh process: the demo path never imports PydanticAI, a provider SDK or fastembed."""
    code = (
        "import sys\n"
        "from forecasttrail.cli import app  # noqa\n"
        "from forecasttrail.agent.demo import run_demo\n"
        "from forecasttrail.agent.worker import GraphWorker\n"
        "from forecasttrail.config import DemoCfg\n"
        f"picks = DemoCfg(**{FIXTURE_PICKS.model_dump()!r})\n"
        f"with GraphWorker.for_store({str(fixture_store_path)!r}) as w:\n"
        "    run_demo(w, picks)\n"
        "bad = [m for m in ('pydantic_ai', 'anthropic', 'openai', 'fastembed') if m in sys.modules]\n"
        "print('LOADED', bad)\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True
    )
    assert "LOADED []" in out.stdout


def test_demo_cli_on_the_built_store() -> None:
    path = get_config().paths.working_store
    if not (path / "manifest.json").is_file():
        pytest.skip(f"no built store at {path}")
    result = invoke(app, ["demo", "--store", str(path)])
    assert result.exit_code == 0, result.output
    assert "22139" in result.output and "christmas_booster" in result.output


def test_demo_cli_reports_a_missing_pick_and_a_missing_store(
    fixture_store_path: Path, tmp_path: Path
) -> None:
    result = invoke(app, ["demo", "--store", str(fixture_store_path)])
    assert result.exit_code == 1 and "22139" in result.output and "list_scope" in result.output
    result = invoke(app, ["demo", "--store", str(tmp_path / "nope")])
    assert result.exit_code == 1 and "store not found" in result.output


# ---------------------------------------------------------------- tool commands


@pytest.mark.parametrize(
    ("args", "expect"),
    [
        (["scope", "--limit", "1"], "1 of 2 shown"),
        (["cycles"], "latest: 2011-W31"),
        (["history", "--sku", "85123A", "--week", "2011-W32"], "2011-W30"),
        (
            ["explain", "--sku", "85123A", "--week", "2011-W32", "--from", "2011-W30",
             "--to", "2011-W31"],
            "price -36.2%",
        ),
        (["fva", "--by", "reason"], "promo expected"),
        (["analogs", "--sku", "23300", "--mode", "day0"], "85123A"),
        (["cold-start", "--sku", "23300"], "weeks since launch"),
        (["cypher", "MATCH (c:Cycle) RETURN c.id AS id ORDER BY id"], "2011-W31"),
    ],
    ids=["scope", "cycles", "history", "explain", "fva", "analogs", "cold_start", "cypher"],
)  # fmt: skip
def test_tool_commands(scope_store_path: Path, args: list[str], expect: str) -> None:
    result = invoke(app, [*args, "--store", str(scope_store_path)], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    assert expect in result.output


@pytest.mark.parametrize(
    ("args", "expect"),
    [
        (["history", "--sku", "99999", "--week", "2011-W32"], "not a known product"),
        (["history", "--sku", OUTSIDE_SKU, "--week", "2011-W32"], "not in the forecast set"),
        (["history", "--sku", "23300", "--week", "2011-W32"], "launch product"),
        (["history", "--sku", "85123A", "--week", "2011-W99"], "zero-padded ISO week"),
        (["history", "--sku", "85123A", "--week", "2011-W50"], "no cycle forecasts"),
        (
            ["explain", "--sku", "85123A", "--week", "2011-W32", "--from", "2011-W29",
             "--to", "2011-W31"],
            "not a planning cycle",
        ),
        (["analogs", "--sku", "23300", "--mode", "week2"], "mode must be 'day0'"),
        (["cold-start", "--sku", "85123A"], "in the forecast set"),
        (["fva", "--by", "sku"], "group_by must be"),
        (["cypher", "CREATE (:X)"], "write clause CREATE"),
    ],
    ids=["unknown_sku", "not_forecast_set", "launch_sku", "bad_week", "unforecast_week",
         "unknown_cycle", "bad_mode", "statistical_sku_cold_start", "bad_group", "write"],
)  # fmt: skip
def test_tool_commands_exit_1_with_the_scope(
    scope_store_path: Path, args: list[str], expect: str
) -> None:
    result = invoke(app, [*args, "--store", str(scope_store_path)], env={"COLUMNS": "300"})
    assert result.exit_code == 1, result.output
    out = " ".join(result.output.split())
    assert expect in out
    if "list_scope" in expect or "known product" in expect or "forecast set" in expect:
        assert "run `ft scope`" in out


def test_every_read_tool_has_a_command() -> None:
    names = {c.name for c in app.registered_commands}
    mirrors = {
        "list_scope": "scope",
        "list_cycles": "cycles",
        "forecast_history": "history",
        "explain_change": "explain",
        "fva_report": "fva",
        "find_analogs": "analogs",
        "cold_start_forecast": "cold-start",
        "run_cypher": "cypher",
    }
    assert set(mirrors) == set(PLANNER_TOOLS)
    assert set(mirrors.values()) <= names
    for cmd in mirrors.values():
        result = invoke(app, [cmd, "--help"])
        assert result.exit_code == 0 and "--store" in result.output


# ---------------------------------------------------------------- MCP server


def test_mcp_tools_read_well_and_include_list_scope(fixture_store_path: Path) -> None:
    async def go() -> None:
        with GraphWorker.for_store(fixture_store_path, read_only=True) as worker:
            async with Client(build_server(worker)) as client:
                listed = (await client.list_tools()).tools
                assert {t.name for t in listed} == set(PLANNER_TOOLS)
                for t in listed:
                    assert t.title and len(t.description or "") > 60, t.name
                    assert t.annotations is not None and t.annotations.read_only_hint
                scope = await client.call_tool("list_scope", {"limit": 1})
                assert scope.structured_content["forecast_skus_page"]["truncated"]  # type: ignore[index]
                bad = await client.call_tool(
                    "forecast_history", {"sku": "99999", "target_week": "2011-W32"}
                )
                assert bad.is_error and "list_scope" in bad.content[0].text  # type: ignore[union-attr]

    asyncio.run(go())


def test_mcp_server_refuses_a_writable_worker() -> None:
    def opener():
        conn = open_store()
        load_fixture(conn)
        return conn

    with GraphWorker(opener) as worker, pytest.raises(NotReadOnlyError):
        build_server(worker)


def _list_tools(params: StdioServerParameters) -> set[str]:
    async def go() -> set[str]:
        async with Client(params) as client:
            return {t.name for t in (await client.list_tools()).tools}

    return asyncio.run(go())


def test_console_script_starts_and_lists_tools(fixture_store_path: Path) -> None:
    exe = Path(sys.executable).with_name("forecasttrail-mcp")
    assert exe.exists(), "console script missing: run `uv sync`"
    params = StdioServerParameters(
        command=str(exe), args=["--store", str(fixture_store_path)], cwd=str(ROOT)
    )
    assert _list_tools(params) == set(PLANNER_TOOLS)


def test_documented_snippets_start_the_server(fixture_store_path: Path) -> None:
    """The Claude Desktop JSON and the Claude Code command, run as written (+ a test store)."""
    docs = ROOT / "docs" / "mcp"
    desktop = json.loads((docs / "claude_desktop_config.json").read_text())["mcpServers"]
    server = desktop["forecasttrail"]
    args = [str(ROOT) if a == "/ABSOLUTE/PATH/TO/forecasttrail" else a for a in server["args"]]
    params = StdioServerParameters(
        command=server["command"], args=[*args, "--store", str(fixture_store_path)], cwd="/"
    )
    assert _list_tools(params) == set(PLANNER_TOOLS)
    command = (
        'claude mcp add --scope user forecasttrail -- uv run --directory "$PWD" forecasttrail-mcp'
    )
    assert command in (docs / "README.md").read_text()
    assert command in (ROOT / "README.md").read_text()
    # The user-scope server, run as `claude` would from another folder ("$PWD" = the clone).
    code_cmd, *code_args = command.split(" -- ")[1].replace('"$PWD"', str(ROOT)).split()
    params = StdioServerParameters(
        command=code_cmd, args=[*code_args, "--store", str(fixture_store_path)], cwd="/"
    )
    assert _list_tools(params) == set(PLANNER_TOOLS)
    project = json.loads((docs / "mcp.json").read_text())["mcpServers"]["forecasttrail"]
    assert [project["command"], *project["args"]] == ["uv", "run", "forecasttrail-mcp"]
    params = StdioServerParameters(
        command=project["command"],
        args=[*project["args"], "--store", str(fixture_store_path)],
        cwd=str(ROOT),
    )
    assert _list_tools(params) == set(PLANNER_TOOLS)


# ---------------------------------------------------------------- ft agent-smoke (stubbed)


class _Models(BaseHTTPRequestHandler):
    names: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        body = json.dumps({"data": [{"id": n} for n in self.names]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture
def fake_ollama() -> Iterator[str]:
    """A local stand-in for Ollama's GET /v1/models (127.0.0.1 only, no network)."""
    server = HTTPServer(("127.0.0.1", 0), _Models)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


def _choice(base_url: str, model: str = "qwen3:8b") -> LlmChoice:
    return LlmChoice("ollama", model, base_url, None, False)


def test_smoke_endpoint_checks(fake_ollama: str) -> None:
    cfg = get_config().llm
    _Models.names = ["qwen3:8b"]
    assert endpoint_problem(_choice(fake_ollama), cfg) is None
    _Models.names = ["llama3"]
    problem = endpoint_problem(_choice(fake_ollama), cfg)
    assert problem is not None and "ollama pull qwen3:8b" in problem
    assert f"FT_LLM_MODEL={cfg.ollama_fallback_model}" in problem
    down = endpoint_problem(_choice(f"http://127.0.0.1:{free_port()}/v1"), cfg)
    assert down is not None and "not reachable" in down and "ollama serve" in down


def test_smoke_run_reports_valid_and_rejected_calls(ro_worker: GraphWorker) -> None:
    def fm(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        n = sum(isinstance(p, ToolCallPart) for m in messages for p in m.parts)
        if n == 0:
            return ModelResponse(
                parts=[
                    ToolCallPart("forecast_history", {"sku": "99999", "target_week": "2011-W32"})
                ]
            )
        if n == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart("forecast_history", {"sku": "85123A", "target_week": "2011-W32"})
                ]
            )
        returns = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        return ModelResponse(parts=[TextPart(f"<think>x</think>{len(returns)} result")])

    calls, answer = run_smoke(ro_worker, "history of 85123A?", FunctionModel(fm))
    assert [(c.tool, c.ok) for c in calls] == [
        ("forecast_history", False),
        ("forecast_history", True),
    ]
    assert "list_scope" in calls[0].detail and '"made_in_cycle":"2011-W31"' in calls[1].detail
    assert answer == "2 result"  # the rejected call came back too; thinking stripped


def test_smoke_cli_exits_2_when_the_endpoint_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    port = free_port()
    monkeypatch.setenv("FT_LLM_PROVIDER", "ollama")
    from forecasttrail.agent import ask  # noqa: PLC0415

    cfg = get_config().llm.model_copy(update={"base_url": f"http://127.0.0.1:{port}/v1"})
    monkeypatch.setattr(ask, "get_config", lambda: get_config().model_copy(update={"llm": cfg}))
    result = invoke(app, ["agent-smoke"])
    assert result.exit_code == 2 and "not reachable" in result.output


def test_smoke_missing_claim_phrases_from_settings() -> None:
    phrases = get_config().llm.smoke_missing_phrases
    misread = "The forecast for 2011-W40 itself is Not Directly Listed in the history."
    assert missing_claim(misread, phrases) == "not directly listed"
    assert missing_claim("There is no forecast for that week.", phrases) == "no forecast for"
    good = "The forecast for 2011-W40 was 82.7 units in cycle 2011-W36 and 174.7 in 2011-W39."
    assert missing_claim(good, phrases) is None


def test_smoke_cli_fails_on_a_missing_forecast_claim(
    monkeypatch: pytest.MonkeyPatch, fixture_store_path: Path
) -> None:
    """A valid tool call is not enough: an answer claiming the target-week forecast is missing
    (stubbed model output, the qwen3:8b misread of 2026-12-08) fails with a clear message."""
    from forecasttrail.agent import ask  # noqa: PLC0415

    answer = "Cycles 2011-W36..W39 are listed, but the forecast for 2011-W40 itself is not "
    answer += "directly listed."
    ok = SmokeCall("forecast_history", {"sku": "22139", "target_week": "2011-W40"}, True, "{}")
    monkeypatch.setattr(ask, "endpoint_problem", lambda choice, cfg: None)
    monkeypatch.setattr(ask, "build_model", lambda choice: "stub")
    monkeypatch.setattr(ask, "demo_store", lambda store: fixture_store_path)
    monkeypatch.setattr(ask, "run_smoke", lambda worker, q, model: ([ok], answer))
    result = invoke(app, ["agent-smoke"])
    assert result.exit_code == 1, result.output
    out = " ".join(result.output.split())
    assert "FAIL: the answer says the forecast for target week" in out
    assert "'not directly listed'" in out and "smoke_missing_phrases" in out
    monkeypatch.setattr(ask, "run_smoke", lambda worker, q, model: ([ok], "W40: 174.7 units"))
    result = invoke(app, ["agent-smoke"])
    assert result.exit_code == 0 and "PASS" in result.output


# ---------------------------------------------------------------- ft writers (pieces)


def test_writers_plan_round_trip() -> None:
    plan = WritersPlan(
        "2011-W42",
        "2011-W41",
        "m",
        [[("load/cycles", {"rows": [{"id": "2011-W42"}]})]],
        [[("agent/record_override", {"sku": "1", "delta_pct": 0.2})]],
    )
    assert WritersPlan.from_json(plan.to_json()) == plan


def test_writers_scratch_store_is_never_the_source(tmp_path: Path) -> None:
    cfg = get_config()
    assert cfg.paths.tmp_stores in scratch_path(cfg).parents
    bad = cfg.model_copy(
        update={"writers": cfg.writers.model_copy(update={"scratch_store": tmp_path / "x"})}
    )
    with pytest.raises(WritersError, match="must be under"):
        scratch_path(bad)
    src = tmp_path / "src"
    src.mkdir()
    with pytest.raises(WritersError, match="must not be the source"):
        copy_store(src, src)


# ---------------------------------------------------------------- explain versions


EXPLAIN_ARGS = {
    "sku": "85123A",
    "target_week": "2011-W32",
    "cycle_from": "2011-W30",
    "cycle_to": "2011-W31",
}


def _explain_entry_points(
    worker: GraphWorker, store: Path, extra: dict[str, str], cli_extra: list[str]
) -> dict[str, str]:
    """explain_change through the tool, the PydanticAI agent tool, MCP and `ft explain`; the
    explainer version each one reports (`extra` / `cli_extra` name a version or not)."""
    from forecasttrail.agent.agents import build_planner_agent  # noqa: PLC0415

    args = {**EXPLAIN_ARGS, **extra}
    out = {"tool": worker.call_tool("explain_change", args).model_dump()["version"]}

    def fm(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        replies = [
            str(p.content)
            for m in messages
            for p in m.parts
            if isinstance(p, ToolReturnPart | RetryPromptPart) and p.tool_name == "explain_change"
        ]
        if not replies:
            return ModelResponse(parts=[ToolCallPart("explain_change", args)])
        return ModelResponse(parts=[TextPart(replies[0])])

    reply = build_planner_agent(FunctionModel(fm)).run_sync("why?", deps=worker).output
    found = re.search(r"""version['"]?\s*[:=]\s*['"](v\d)""", reply)
    assert found, reply
    out["agent"] = found.group(1)

    async def go() -> str:
        async with Client(build_server(worker)) as client:
            res = await client.call_tool("explain_change", args)
            assert not res.is_error, res.content
            return json.loads(res.content[0].text)["version"]  # type: ignore[union-attr]

    out["mcp"] = asyncio.run(go())
    cli_args = ["explain", "--sku", "85123A", "--week", "2011-W32", "--from", "2011-W30",
                "--to", "2011-W31", "--store", str(store), *cli_extra]  # fmt: skip
    result = invoke(app, cli_args, env={"COLUMNS": "300"})
    assert result.exit_code == 0, result.output
    out["cli"] = next(v for v in ("v1", "v2") if f"(explainer {v})" in result.output)
    return out


def test_explain_v1_is_the_default_and_v2_is_callable(
    fixture_store_path: Path, ro_worker: GraphWorker
) -> None:
    """Owner (plan WP5.3): v1 stays the default, v2 (explain/change_lineage, $eps from
    settings) is callable through the tool, the agent tool, MCP and `ft explain --version v2`."""
    assert get_config().agent.explain_default_version == "v1"
    for want, extra, cli_extra in (
        ("v1", {}, []),
        ("v1", {"version": "v1"}, ["--version", "v1"]),
        ("v2", {"version": "v2"}, ["--version", "v2"]),
    ):
        got = _explain_entry_points(ro_worker, fixture_store_path, extra, cli_extra)
        assert set(got.values()) == {want}, (extra, got)
    v1 = ro_worker.call_tool("explain_change", {**EXPLAIN_ARGS, "version": "v1"})
    # ADR-0023: one stored effect per listed change (fixture MOVED edges)
    dumped = v1.model_dump()
    drivers = dumped["drivers"]
    assert all("changes" not in d for d in drivers)  # grouped by change, not by driver
    (price,) = dumped["changes"]
    assert price["effect_ratio"] == pytest.approx(1 / (1 - MOVED_EFFECT))
    assert "effect" not in price  # owner rule: only the ratio is returned
    assert [r["driver"] for r in price["reached_via"]] == ["price"]
    v2 = ro_worker.call_tool("explain_change", {**EXPLAIN_ARGS, "version": "v2"}).model_dump()
    assert [d["driver"] for d in v2["drivers"]] == [d["driver"] for d in drivers]  # same rows


@pytest.fixture
def default_v2(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings with explain_default_version = v2, seen by the tool layer."""
    from forecasttrail.agent import tools  # noqa: PLC0415

    cfg = get_config()
    patched = cfg.model_copy(
        update={"agent": cfg.agent.model_copy(update={"explain_default_version": "v2"})}
    )
    monkeypatch.setattr(tools, "get_config", lambda: patched)


def test_every_entry_point_reads_the_configured_explain_default(
    default_v2: None, fixture_store_path: Path, ro_worker: GraphWorker
) -> None:
    """With the default switched to v2 in settings, every entry point that does not name a
    version runs v2; naming v1 still gives v1."""
    got = _explain_entry_points(ro_worker, fixture_store_path, {}, [])
    assert set(got.values()) == {"v2"}, got
    got = _explain_entry_points(ro_worker, fixture_store_path, {"version": "v1"},
                                ["--version", "v1"])  # fmt: skip
    assert set(got.values()) == {"v1"}, got
    # make demo (it does not name a version): its explain section reports v2
    console = demo_mod.console
    # later demo sections may lack fixture data: only the explain section matters here
    with console.capture() as cap, contextlib.suppress(demo_mod.ToolError):
        demo_mod.run_demo(ro_worker, FIXTURE_PICKS)
    assert "(explainer v2)" in strip_ansi(cap.get())
