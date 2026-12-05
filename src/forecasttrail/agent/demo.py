"""`ft demo`: play recorded agent sessions against a store, no API key needed.

Every tool call in runs/replay/*.json is re-executed live (read-only) against the store; only
the LLM text (prompt and answer) is replayed. Registered in cli.py.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel

from forecasttrail.agent.replay import PlaybackReport, load_session, play_session, session_files
from forecasttrail.agent.worker import GraphWorker
from forecasttrail.config import get_config

console = Console()
PREVIEW_CHARS = 600


def _show(report: PlaybackReport, name: str) -> None:
    s = report.session
    console.rule(f"[bold]{name}[/] ({s.agent} agent, recorded with {s.model})")
    console.print(Panel(s.prompt, title="prompt (recorded)", border_style="cyan"))
    for call in report.calls:
        args = json.dumps(call.record.args, ensure_ascii=False)
        if not call.executed:
            console.print(
                f"[yellow]tool[/] {call.record.tool}({args}) [dim]write: recorded "
                "result shown, not re-executed[/]"
            )
            body = call.record.result
        else:
            status = "[green]live = recorded[/]" if not call.mismatches else "[red]MISMATCH[/]"
            console.print(f"[yellow]tool[/] {call.record.tool}({args}) {status}")
            body = call.live_result if call.live_error is None else {"error": call.live_error}
        text = json.dumps(body, ensure_ascii=False)
        console.print(
            f"  [dim]{text[:PREVIEW_CHARS]}{'...' if len(text) > PREVIEW_CHARS else ''}[/]"
        )
        for m in call.mismatches:
            console.print(f"  [red]differs at {m}[/]")
    console.print(Panel(s.answer, title="answer (recorded LLM text)", border_style="green"))


def demo(
    store: Annotated[
        Path | None, typer.Option(help="Store to query (default: the committed .rl store)")
    ] = None,
    replay_dir: Annotated[
        Path | None, typer.Option(help="Directory of recorded sessions (default: runs/replay)")
    ] = None,
    strict: Annotated[
        bool, typer.Option(help="Exit 1 when a live tool result differs from the recording")
    ] = False,
) -> None:
    """Replay recorded agent sessions; tool calls run live against the store (no API key)."""
    cfg = get_config()
    store = store or cfg.paths.committed_store
    replay_dir = replay_dir or cfg.paths.replay_dir
    if not store.exists():
        console.print(f"[red]store not found: {store}[/] (build it, or pass --store)")
        raise typer.Exit(1)
    files = session_files(replay_dir)
    if not files:
        console.print(f"no recorded sessions in {replay_dir}")
        return
    mismatched = 0
    with GraphWorker.for_store(store, read_only=True) as worker:
        for path in files:
            report = play_session(load_session(path), worker)
            _show(report, path.name)
            mismatched += 0 if report.ok else 1
    if mismatched:
        console.print(f"[red]{mismatched} session(s) differ from the live store[/]")
        if strict:
            raise typer.Exit(1)
    else:
        console.print(f"[green]{len(files)} session(s) replayed; every tool result matches[/]")
