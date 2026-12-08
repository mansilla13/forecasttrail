"""`ft agent` (`make agent`): ask the PydanticAI planner agent a question (optional LLM path).

The model comes from settings [llm] (default: local Ollama, no key) or FT_LLM_PROVIDER /
FT_LLM_MODEL / *_API_KEY in .env (agent/llm.py). The store opens read-only; the agent has only
the read tools. `make demo` and the MCP server need no model at all.
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer
from rich.console import Console

from forecasttrail.agent.demo import demo_store
from forecasttrail.agent.llm import LlmChoice, LlmConfigError, build_model, resolve_llm
from forecasttrail.agent.worker import GraphWorker
from forecasttrail.config import LlmCfg, get_config

if TYPE_CHECKING:
    from pydantic_ai.messages import ModelMessage
    from pydantic_ai.models import Model

console = Console()
PREVIEW = 400


def _answer(worker: GraphWorker, question: str, model: Model) -> str:
    from forecasttrail.agent.agents import run_planner  # noqa: PLC0415 - loads pydantic_ai

    return run_planner(worker, question, model=model)


def agent(
    question: Annotated[
        str | None, typer.Argument(help="Question (omit for a prompt loop)")
    ] = None,
    store: Annotated[
        Path | None,
        typer.Option(help="Store to query (default: the committed .rl, else the working store)"),
    ] = None,
) -> None:
    """Ask the planner agent (LLM from settings [llm] / .env; default local Ollama)."""
    choice = resolve_llm()
    try:
        model = build_model(choice)
    except LlmConfigError as err:
        console.print(f"[red]{err}[/] (see .env.example; `make demo` needs no LLM)")
        raise typer.Exit(1) from err
    path = demo_store(store)
    if path is None:
        console.print("[red]no store found[/] (run `make build`, or pass --store)")
        raise typer.Exit(1)
    console.print(f"Planner agent: {choice.provider} {choice.status}; store {path} (read-only)")
    with GraphWorker.for_store(path, read_only=True) as worker:
        while True:
            q = question if question is not None else console.input("[bold]question>[/] ").strip()
            if not q:
                break
            try:
                console.print(_answer(worker, q, model))
            except Exception as err:  # provider errors: unreachable endpoint, auth, rate limit
                hint = " Is Ollama running (`ollama serve`)?" if choice.provider == "ollama" else ""
                console.print(f"[red]model call failed: {err}[/]{hint}")
                raise typer.Exit(1) from err
            if question is not None:
                break


# ---------------------------------------------------------------- make agent-smoke (manual)


@dataclass
class SmokeCall:
    tool: str
    args: dict[str, Any]
    ok: bool  # the arguments validated and the tool returned a result
    detail: str  # result preview or the error sent back to the model


def endpoint_problem(choice: LlmChoice, cfg: LlmCfg) -> str | None:
    """None when the configured model can be reached; else a message saying what to do.

    Ollama: GET <base_url>/models (OpenAI-compatible) and check the model is pulled. Hosted
    providers: only the key is checked here (the real call below tests the rest)."""
    if not choice.ready:
        return f"LLM not usable: {choice.status} (see .env.example)"
    if choice.provider != "ollama" or choice.base_url is None:
        return None
    url = choice.base_url.rstrip("/") + "/models"
    try:
        with urllib.request.urlopen(url, timeout=cfg.smoke_connect_timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError) as err:
        return (
            f"Ollama is not reachable at {choice.base_url} ({err}). Start it (`ollama serve`) "
            "or set [llm] base_url in config/settings.toml."
        )
    names = {str(m.get("id")) for m in body.get("data", []) if isinstance(m, dict)}
    if choice.model not in names:
        have = ", ".join(sorted(names)) or "none"
        return (
            f"model {choice.model!r} is not pulled in Ollama (available: {have}). Run "
            f"`ollama pull {choice.model}`, or use the fallback: "
            f"FT_LLM_MODEL={cfg.ollama_fallback_model} in .env."
        )
    return None


def smoke_calls(messages: list[ModelMessage]) -> list[SmokeCall]:
    """Tool calls of a run, each marked ok when the tool returned (not a retry prompt)."""
    from pydantic_ai.messages import RetryPromptPart, ToolCallPart, ToolReturnPart  # noqa: PLC0415

    calls: dict[str, SmokeCall] = {}
    for message in messages:
        for part in message.parts:
            if isinstance(part, ToolCallPart):
                calls[part.tool_call_id] = SmokeCall(part.tool_name, part.args_as_dict(), False, "")
            elif isinstance(part, ToolReturnPart) and part.tool_call_id in calls:
                call = calls[part.tool_call_id]
                call.ok = part.outcome == "success"
                call.detail = str(part.model_response_str())[:PREVIEW]
            elif isinstance(part, RetryPromptPart) and part.tool_call_id in calls:
                calls[part.tool_call_id].detail = str(part.model_response())[:PREVIEW]
    return list(calls.values())


def missing_claim(answer: str, phrases: list[str]) -> str | None:
    """The first phrase of settings [llm] smoke_missing_phrases found in the answer
    (case-insensitive), else None. A hit means the model claimed the target-week forecast is
    missing although every forecast_history row is a forecast for that week."""
    low = answer.lower()
    return next((p for p in phrases if p.lower() in low), None)


def run_smoke(
    worker: GraphWorker, question: str, model: Model | str
) -> tuple[list[SmokeCall], str]:
    from forecasttrail.agent.agents import build_planner_agent, require_read_only  # noqa: PLC0415

    run = build_planner_agent(model).run_sync(question, deps=require_read_only(worker))
    return smoke_calls(run.all_messages()), run.output


def agent_smoke(
    store: Annotated[
        Path | None,
        typer.Option(help="Store to query (default: the committed .rl, else the working store)"),
    ] = None,
) -> None:
    """Manual check of the configured LLM: one planner question must produce a valid tool call
    and an answer that does not claim the target-week forecast is missing.

    Not part of make check or CI (needs a running model). Exit 0 = pass, 1 = the model made no
    valid tool call or failed, 2 = endpoint / configuration problem."""
    cfg = get_config()
    choice = resolve_llm(cfg.llm)
    if problem := endpoint_problem(choice, cfg.llm):
        console.print(f"[red]{problem}[/]")
        raise typer.Exit(2)
    path = demo_store(store)
    if path is None:
        console.print("[red]no store found[/] (run `make build`, or pass --store)")
        raise typer.Exit(2)
    question = cfg.llm.smoke_question.format(sku=cfg.demo.sku, week=cfg.demo.week)
    console.print(f"model: {choice.provider} {choice.status}\nstore: {path}\nquestion: {question}")
    with GraphWorker.for_store(path, read_only=True) as worker:
        try:
            calls, answer = run_smoke(worker, question, build_model(choice))
        except Exception as err:  # unreachable endpoint mid-run, auth, model errors
            console.print(f"[red]model call failed: {err}[/]")
            raise typer.Exit(1) from err
    for c in calls:
        mark = "[green]ok[/]" if c.ok else "[red]rejected[/]"
        console.print(f"tool call {c.tool}({json.dumps(c.args, ensure_ascii=False)}) {mark}")
        console.print(f"  [dim]{c.detail}[/]")
    console.print(f"answer:\n{answer}")
    if not any(c.ok for c in calls):
        console.print("[red]FAIL: the model made no valid tool call[/]")
        raise typer.Exit(1)
    if phrase := missing_claim(answer, cfg.llm.smoke_missing_phrases):
        console.print(
            f"FAIL: the answer says the forecast for target week {cfg.demo.week} is missing "
            f"(matched {phrase!r} from [llm] smoke_missing_phrases), but every "
            "forecast_history row is a forecast for that week, made in a different cycle",
            style="red",
            markup=False,
        )
        raise typer.Exit(1)
    console.print(
        "[green]PASS: the model called a planner tool with valid arguments and did not claim "
        "the target-week forecast is missing[/]"
    )
