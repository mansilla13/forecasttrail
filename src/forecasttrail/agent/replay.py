"""Recorded agent sessions (runs/replay/*.json): record a live run, play it back without a key.

Format `forecasttrail.replay/v1` (one JSON object per file, see `ReplaySession`):

    {
      "format": "forecasttrail.replay/v1",
      "agent": "planner",                      # or "override"
      "model": "anthropic:claude-sonnet-5-5",  # the model that wrote the answer
      "recorded_at": "2026-12-08T10:00:00Z",
      "context": {},                           # deps the LLM does not see, e.g. {"planner": "Sam"}
      "prompt": "Why did ...?",
      "tool_calls": [
        {"tool": "explain_change", "args": {...}, "result": {...}}   # or "error": "..."
      ],
      "answer": "The forecast dropped because ..."
    }

`result` is the tool's pydantic model dumped in JSON mode. Playback re-executes every read
tool call live against a store (on a GraphWorker thread) and replays only the LLM text: the
prompt and the answer. Live results that differ from the recorded ones are flagged as
mismatches (the answer may be stale). Writes (record_override) are never re-executed: playback
opens stores read-only and shows the recorded write result.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from forecasttrail.agent.tools import (
    OVERRIDE_READ_TOOLS,
    PLANNER_TOOLS,
    WRITE_TOOLS,
    ToolError,
    jsonable,
)
from forecasttrail.agent.worker import GraphWorker

if TYPE_CHECKING:
    from pydantic_ai import Agent

FORMAT = "forecasttrail.replay/v1"
REPLAYABLE_TOOLS = tuple(dict.fromkeys((*PLANNER_TOOLS, *OVERRIDE_READ_TOOLS)))
PLANNER_SCOPED_TOOLS = ("latest_forecasts", "planner_profile", "record_override")


class ToolCallRecord(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    result: Any = None
    error: str | None = None


class ReplaySession(BaseModel):
    format: Literal["forecasttrail.replay/v1"] = FORMAT
    agent: Literal["planner", "override"]
    model: str
    recorded_at: datetime
    context: dict[str, Any] = Field(default_factory=dict)
    prompt: str
    tool_calls: list[ToolCallRecord]
    answer: str


def load_session(path: Path) -> ReplaySession:
    return ReplaySession.model_validate_json(path.read_text(encoding="utf-8"))


def save_session(session: ReplaySession, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(session.model_dump(mode="json"), indent=2, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------- recorder


def _result_json(content: Any) -> Any:
    if isinstance(content, BaseModel):
        return content.model_dump(mode="json")
    return jsonable(content)


def _error_text(content: Any) -> str:
    return content if isinstance(content, str) else json.dumps(jsonable(content))


def record_session[D](
    agent: Agent[D, str],
    prompt: str,
    deps: D,
    *,
    agent_name: Literal["planner", "override"],
    context: Mapping[str, Any] | None = None,
    model: Any = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> ReplaySession:
    """Run the agent live once and capture prompt, tool calls, results and answer.

    Needs a real model (and key) for a recording worth committing; tests use FunctionModel.
    """
    # pydantic_ai is imported here so `ft demo` (playback only) stays light.
    from pydantic_ai.messages import (  # noqa: PLC0415
        ModelResponse,
        RetryPromptPart,
        ToolCallPart,
        ToolReturnPart,
    )

    run = agent.run_sync(prompt, deps=deps, model=model)
    calls: dict[str, ToolCallRecord] = {}
    order: list[str] = []
    model_name = ""
    for message in run.all_messages():
        if isinstance(message, ModelResponse) and message.model_name:
            model_name = message.model_name
        for part in message.parts:
            if isinstance(part, ToolCallPart):
                calls[part.tool_call_id] = ToolCallRecord(
                    tool=part.tool_name, args=part.args_as_dict()
                )
                order.append(part.tool_call_id)
            elif isinstance(part, ToolReturnPart) and part.tool_call_id in calls:
                if part.outcome == "success":
                    calls[part.tool_call_id].result = _result_json(part.content)
                else:  # 'retried' = a ToolError sent back to the model as ModelRetry
                    calls[part.tool_call_id].error = _error_text(part.content)
            elif isinstance(part, RetryPromptPart) and part.tool_call_id in calls:
                calls[part.tool_call_id].error = _error_text(part.content)
    return ReplaySession(
        agent=agent_name,
        model=model_name or str(model or agent.model),
        recorded_at=now(),
        context=dict(context or {}),
        prompt=prompt,
        tool_calls=[calls[i] for i in order],
        answer=str(run.output),
    )


# ---------------------------------------------------------------- player


def diff_json(recorded: Any, live: Any, path: str = "$", *, rel_tol: float = 1e-6) -> list[str]:
    """Paths where two JSON values differ (floats compared with a relative tolerance)."""
    if isinstance(recorded, bool) or isinstance(live, bool):
        same = type(recorded) is type(live) and recorded == live
        return [] if same else [path]
    if isinstance(recorded, int | float) and isinstance(live, int | float):
        return [] if math.isclose(recorded, live, rel_tol=rel_tol, abs_tol=1e-9) else [path]
    if isinstance(recorded, dict) and isinstance(live, dict):
        out: list[str] = []
        for key in sorted(set(recorded) | set(live)):
            if key not in recorded or key not in live:
                out.append(f"{path}.{key}")
            else:
                out.extend(diff_json(recorded[key], live[key], f"{path}.{key}", rel_tol=rel_tol))
        return out
    if isinstance(recorded, list) and isinstance(live, list):
        if len(recorded) != len(live):
            return [f"{path} (length {len(recorded)} != {len(live)})"]
        out = []
        for i, (r, v) in enumerate(zip(recorded, live, strict=True)):
            out.extend(diff_json(r, v, f"{path}[{i}]", rel_tol=rel_tol))
        return out
    return [] if recorded == live else [path]


@dataclass
class PlayedCall:
    record: ToolCallRecord
    live_result: Any = None
    live_error: str | None = None
    executed: bool = True
    mismatches: list[str] = field(default_factory=list)


@dataclass
class PlaybackReport:
    session: ReplaySession
    calls: list[PlayedCall]

    @property
    def mismatches(self) -> list[str]:
        return [f"{c.record.tool}: {m}" for c in self.calls for m in c.mismatches]

    @property
    def ok(self) -> bool:
        return not self.mismatches


def play_session(session: ReplaySession, worker: GraphWorker) -> PlaybackReport:
    """Re-execute every recorded read tool call live; compare with the recorded results."""
    played: list[PlayedCall] = []
    for rec in session.tool_calls:
        if rec.tool in WRITE_TOOLS:
            played.append(PlayedCall(record=rec, executed=False))
            continue
        args = dict(rec.args)
        if rec.tool in PLANNER_SCOPED_TOOLS and "planner" in session.context:
            args.setdefault("planner", session.context["planner"])
        call = PlayedCall(record=rec)
        try:
            call.live_result = worker.call_tool(
                rec.tool, args, allowed=REPLAYABLE_TOOLS
            ).model_dump(mode="json")
        except ToolError as err:
            call.live_error = str(err)
        if rec.error is not None or call.live_error is not None:
            if (rec.error is None) != (call.live_error is None):
                call.mismatches.append(
                    f"recorded {'error' if rec.error else 'result'}, live "
                    f"{'error: ' + str(call.live_error) if call.live_error else 'result'}"
                )
        else:
            call.mismatches = diff_json(rec.result, call.live_result)
        played.append(call)
    return PlaybackReport(session=session, calls=played)


def session_files(replay_dir: Path) -> list[Path]:
    return sorted(replay_dir.glob("*.json"))
