"""Opening Relate stores and running transactions safely.

Relate rules this module encodes (verified on relate-db 1.5.0):
- One writer process per store: a second writable connect() fails with "storage locked".
  Readers use read_only=True. Shared writes go through `relate serve` (see agent/writers).
- Connections are thread-affine: use a connection only on the thread that opened it.
- Errors carry `.retryable`; retry a transaction only when it is True.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import relate

MEMORY = ":memory:"


def open_store(path: Path | str = MEMORY, *, read_only: bool = False) -> relate.Connection:
    """Open a Relate store: ':memory:', a directory, or a single `.rl` file.

    A directory or `.rl` path that does not exist yet is created (writable mode only).
    """
    target = str(path)
    if target != MEMORY and not read_only:
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    if read_only:
        return relate.connect(target, read_only=True)
    return relate.connect(target)


@contextmanager
def transaction(conn: relate.Connection) -> Iterator[relate.Connection]:
    """Group statements into one transaction; commit on success, roll back on error."""
    previous = conn.autocommit
    conn.autocommit = False
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.autocommit = previous


def with_retry[T](work: Callable[[], T], *, attempts: int = 3, backoff_s: float = 0.2) -> T:
    """Run `work`, retrying only on errors Relate marks as retryable (write conflicts)."""
    for attempt in range(1, attempts + 1):
        try:
            return work()
        except relate.Error as err:
            if not getattr(err, "retryable", False) or attempt == attempts:
                raise
            time.sleep(backoff_s * 2 ** (attempt - 1))
    raise RuntimeError("unreachable")  # pragma: no cover
