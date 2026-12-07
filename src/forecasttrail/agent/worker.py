"""One Relate connection on one worker thread (Relate connections are thread-affine).

PydanticAI runs sync tools on AnyIO worker threads and MCP servers run handlers on an event
loop, so neither may touch a connection directly. `GraphWorker` opens the connection on its own
single thread and runs every tool call there; callers submit work and wait (sync or async).
No pool: one store, one connection, one thread (design doc "Thread affinity").
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Self

import relate
from pydantic import BaseModel

from forecasttrail.agent.tools import PLANNER_TOOLS, Embedder, ToolEnv, call_tool
from forecasttrail.graph import open_store


class GraphWorker:
    """Owns a ToolEnv (connection + embedder) on a dedicated thread."""

    def __init__(
        self,
        opener: Callable[[], relate.Connection],
        *,
        read_only: bool = False,
        embed: Embedder | None = None,
        name: str = "ft-graph",
    ) -> None:
        """`read_only` declares that `opener` opens the store with read_only=True; only then
        will run_cypher run on this worker (the planner agent and MCP server use for_store)."""
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name)
        self._env: ToolEnv | None = None
        self.read_only = read_only

        def _open() -> None:
            self._env = ToolEnv(conn=opener(), embed=embed, read_only=read_only)

        self._pool.submit(_open).result()

    @classmethod
    def for_store(
        cls, path: Path | str, *, read_only: bool = True, embed: Embedder | None = None
    ) -> GraphWorker:
        """Worker on a store path; read-only unless the caller is the (single) writer."""
        return cls(lambda: open_store(path, read_only=read_only), read_only=read_only, embed=embed)

    def submit[T](self, fn: Callable[[ToolEnv], T]) -> Future[T]:
        def _run() -> T:
            assert self._env is not None, "worker is closed"
            return fn(self._env)

        return self._pool.submit(_run)

    def run[T](self, fn: Callable[[ToolEnv], T]) -> T:
        return self.submit(fn).result()

    async def arun[T](self, fn: Callable[[ToolEnv], T]) -> T:
        return await asyncio.wrap_future(self.submit(fn))

    def call_tool(
        self, name: str, args: Mapping[str, Any], *, allowed: tuple[str, ...] = PLANNER_TOOLS
    ) -> BaseModel:
        return self.run(lambda env: call_tool(env, name, args, allowed=allowed))

    async def acall_tool(
        self, name: str, args: Mapping[str, Any], *, allowed: tuple[str, ...] = PLANNER_TOOLS
    ) -> BaseModel:
        return await self.arun(lambda env: call_tool(env, name, args, allowed=allowed))

    def close(self) -> None:
        if self._env is not None:

            def _close() -> None:
                assert self._env is not None
                self._env.conn.close()
                self._env = None

            self._pool.submit(_close).result()
        self._pool.shutdown(wait=True)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
