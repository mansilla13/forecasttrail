"""Deterministic CLI invocation for tests: the same plain output locally and on CI.

On GitHub Actions Typer/Rich force a terminal (GITHUB_ACTIONS, FORCE_COLOR are read at import),
so --help and tables carry ANSI codes and substring assertions fail. `invoke` runs the command
with NO_COLOR=1, TERM=dumb, COLUMNS=200 (callers may override, e.g. COLUMNS) and returns the
result with ANSI escape codes stripped from its output.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import typer
from typer.testing import CliRunner

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
PLAIN_ENV: dict[str, str | None] = {
    "NO_COLOR": "1",
    "TERM": "dumb",
    "COLUMNS": "200",
    "FORCE_COLOR": None,  # None unsets the variable for the invocation
    "PY_COLORS": None,
}


def strip_ansi(text: str) -> str:
    return ANSI.sub("", text)


@dataclass(frozen=True)
class PlainResult:
    exit_code: int
    output: str
    exception: BaseException | None


def invoke(
    app: typer.Typer, args: Sequence[str], env: Mapping[str, str | None] | None = None
) -> PlainResult:
    result = CliRunner().invoke(app, list(args), env={**PLAIN_ENV, **(env or {})})
    return PlainResult(result.exit_code, strip_ansi(result.output), result.exception)
