"""Run `relate serve` on a store for the length of a `with` block (two-writer demo and test).

Bolt on a free local port, auth from a fresh random token passed through RELATE_AUTH (the same
path as `make serve`, so the token never shows in `ps`). Needs the Relate CLI on PATH.
"""

from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import neo4j

from forecasttrail.config import get_config


class ServeError(RuntimeError):
    """relate serve is missing or did not start."""


@dataclass(frozen=True)
class Served:
    uri: str
    user: str
    token: str
    log: Path

    @property
    def auth(self) -> tuple[str, str]:
        return (self.user, self.token)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def relate_cli() -> str | None:
    return shutil.which("relate")


@contextmanager
def serve_store(store: Path, log: Path, *, ready_timeout_s: float) -> Iterator[Served]:
    """`relate serve --database store --bolt <free port>`; terminated when the block exits."""
    exe = relate_cli()
    if exe is None:
        raise ServeError("the Relate CLI (`relate`) is not on PATH; `relate serve` needs it")
    port = free_port()
    token = secrets.token_hex(16)
    user = get_config().agent.bolt_user
    log.parent.mkdir(parents=True, exist_ok=True)
    out = log.open("w")
    env = {**os.environ, "RELATE_AUTH": f"{user}:{token}"}
    proc = subprocess.Popen(
        [exe, "serve", "--database", str(store), "--bolt", str(port)],
        stdout=out,
        stderr=subprocess.STDOUT,
        env=env,
    )
    served = Served(f"bolt://127.0.0.1:{port}", user, token, log)
    try:
        deadline = time.monotonic() + ready_timeout_s
        while True:
            try:
                with neo4j.GraphDatabase.driver(served.uri, auth=served.auth) as d:
                    d.verify_connectivity()
                break
            except Exception as err:  # not listening yet
                if proc.poll() is not None or time.monotonic() > deadline:
                    out.flush()
                    raise ServeError(f"relate serve did not start: {log.read_text()}") from err
                time.sleep(0.2)
        yield served
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        out.close()
