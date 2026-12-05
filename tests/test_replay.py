"""WP7a: replay format round trip, playback against the fixture store, `ft demo`."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from typer.testing import CliRunner

from forecasttrail.agent.agents import build_planner_agent
from forecasttrail.agent.replay import (
    ReplaySession,
    diff_json,
    load_session,
    play_session,
    record_session,
    save_session,
)
from forecasttrail.agent.worker import GraphWorker
from forecasttrail.cli import app

REPLAY_FIXTURES = Path(__file__).parent / "fixtures" / "replay"
PLANNER_SESSION = REPLAY_FIXTURES / "fixture_planner.json"
OVERRIDE_SESSION = REPLAY_FIXTURES / "fixture_override.json"


@pytest.fixture
def ro_worker(fixture_store_path: Path) -> Iterator[GraphWorker]:
    with GraphWorker.for_store(fixture_store_path, read_only=True) as worker:
        yield worker


def test_hand_written_session_round_trips(tmp_path: Path) -> None:
    session = load_session(PLANNER_SESSION)
    assert session.agent == "planner" and len(session.tool_calls) == 4
    again = load_session(save_session(session, tmp_path / "s.json"))
    assert again == session
    raw = json.loads((tmp_path / "s.json").read_text())
    assert set(raw) == {
        "format",
        "agent",
        "model",
        "recorded_at",
        "context",
        "prompt",
        "tool_calls",
        "answer",
    }


def test_playback_matches_the_fixture_store(ro_worker: GraphWorker) -> None:
    report = play_session(load_session(PLANNER_SESSION), ro_worker)
    assert report.ok, report.mismatches
    assert [c.record.tool for c in report.calls] == [
        "list_cycles",
        "forecast_history",
        "explain_change",
        "run_cypher",
    ]
    assert report.calls[3].live_error is not None  # the write was rejected live, as recorded


def test_playback_flags_a_changed_result(ro_worker: GraphWorker) -> None:
    session = load_session(PLANNER_SESSION)
    session.tool_calls[1].result["points"][0]["value"] = 99.0
    session.tool_calls[3].error = None  # recorded as success, but live it is rejected
    session.tool_calls[3].result = {"columns": [], "rows": [], "truncated": False, "row_cap": 100}
    report = play_session(session, ro_worker)
    assert report.mismatches == [
        "forecast_history: $.points[0].value",
        "run_cypher: recorded result, live error: run_cypher accepts one read-only query only: "
        "write clause DETACH; write clause DELETE",
    ]


def test_override_playback_never_reexecutes_writes(ro_worker: GraphWorker) -> None:
    report = play_session(load_session(OVERRIDE_SESSION), ro_worker)
    assert report.ok, report.mismatches
    profile, write = report.calls
    assert profile.executed and profile.live_result["persona"] == "sandbagger (simulated)"
    assert not write.executed  # the store is read-only; the recorded write is shown as is


def test_diff_json_tolerates_float_noise() -> None:
    assert diff_json({"a": [1.0, "x"]}, {"a": [1.0 + 1e-12, "x"]}) == []
    assert diff_json({"a": 1}, {"b": 1}) == ["$.a", "$.b"]
    assert diff_json([1], [1, 2]) == ["$ (length 1 != 2)"]
    assert diff_json(True, 1) == ["$"]


def test_recorder_then_player_round_trip(ro_worker: GraphWorker, tmp_path: Path) -> None:
    """The recorder captures a (FunctionModel) run; the player re-executes it with no model."""

    def fm(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        returns = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if not returns:
            return ModelResponse(
                parts=[
                    ToolCallPart("fva_report", {"group_by": "reason"}, tool_call_id="c1"),
                    ToolCallPart("run_cypher", {"query": "CREATE (:X)"}, tool_call_id="c2"),
                ]
            )
        return ModelResponse(parts=[TextPart("stock risk overrides helped (simulated)")])

    session = record_session(
        build_planner_agent(FunctionModel(fm)),
        "Did overrides help?",
        ro_worker,
        agent_name="planner",
        now=lambda: datetime(2026, 12, 4, tzinfo=UTC),
    )
    assert session.model.startswith("function:")
    assert [c.tool for c in session.tool_calls] == ["fva_report", "run_cypher"]
    assert session.tool_calls[0].result["rows"][0]["group"] == "promo expected"
    assert session.tool_calls[1].error and "write clause CREATE" in session.tool_calls[1].error
    assert session.answer == "stock risk overrides helped (simulated)"
    path = save_session(session, tmp_path / "rec.json")
    report = play_session(ReplaySession.model_validate_json(path.read_text()), ro_worker)
    assert report.ok, report.mismatches


def test_ft_demo_plays_sessions(fixture_store_path: Path, tmp_path: Path) -> None:
    replay_dir = tmp_path / "replay"
    for src in (PLANNER_SESSION, OVERRIDE_SESSION):
        save_session(load_session(src), replay_dir / src.name)
    runner = CliRunner()
    args = ["demo", "--store", str(fixture_store_path), "--replay-dir", str(replay_dir), "--strict"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "2 session(s) replayed" in result.output
    assert "The forecast fell" in result.output

    stale = load_session(PLANNER_SESSION)
    stale.tool_calls[1].result["points"][0]["value"] = 99.0
    save_session(stale, replay_dir / "fixture_planner.json")
    assert runner.invoke(app, args).exit_code == 1
    assert runner.invoke(app, args[:-1]).exit_code == 0  # mismatch is a warning without --strict


def test_ft_demo_missing_store(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["demo", "--store", str(tmp_path / "nope.rl")])
    assert result.exit_code == 1
    assert "store not found" in result.output
