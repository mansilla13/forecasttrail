"""Opening Relate stores and running transactions safely.

Relate rules this module encodes (verified on relate-db 1.5.0):
- One writer process per store: a second writable connect() fails with "storage locked".
  Readers use read_only=True. Shared writes go through `relate serve` (see agent/writers).
- Connections are thread-affine: use a connection only on the thread that opened it.
- Errors carry `.retryable`; retry a transaction only when it is True. The same holds for
  neo4j driver errors (`is_retryable()`) raised by Bolt writers going through `relate serve`.
- Retry policy (attempts, backoff base, total-wait cap) lives in `[graph]` of settings.toml.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import relate

from forecasttrail.config import get_config

MEMORY = ":memory:"

logger = logging.getLogger("forecasttrail.graph")

# Private RNG for backoff jitter: never touches the global `random` state.
_JITTER_RNG = random.Random()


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


class RetryGaveUpError(Exception):
    """A retryable error persisted until the attempt limit or the backoff cap was reached.

    `__cause__` (and `last_error`) is the original Relate / neo4j error, so its `retryable`,
    `kind` or `gql_status` stay reachable.
    """

    def __init__(
        self,
        *,
        attempts: int,
        backoff_s: float,
        reason: Literal["attempts", "wait_cap"],
        limit: float,
        last_error: BaseException,
    ) -> None:
        self.attempts = attempts
        self.backoff_s = backoff_s
        self.reason = reason
        self.last_error = last_error
        why = (
            f"attempt limit {int(limit)} reached"
            if reason == "attempts"
            else f"backoff cap {limit:.2f} s reached"
        )
        super().__init__(
            f"gave up after {attempts} attempts and {backoff_s:.2f} s of backoff ({why}): "
            f"{last_error}"
        )


@dataclass
class RetryStats:
    """Retry counters, accumulated across every `with_retry` call that receives this object."""

    retries: int = 0  # retryable failures that were retried
    gave_up: int = 0  # calls that ended with a retryable error (attempts or wait cap exhausted)
    total_wait_s: float = 0.0  # backoff sleep requested, summed over calls


def is_retryable(err: BaseException) -> bool:
    """True for a Relate error with `retryable` set or a neo4j driver error with is_retryable()."""
    if isinstance(err, relate.Error):
        return bool(getattr(err, "retryable", False))
    try:  # lazy: the neo4j driver is only needed by Bolt writers
        from neo4j.exceptions import DriverError, Neo4jError  # noqa: PLC0415
    except ImportError:  # pragma: no cover - neo4j is a project dependency
        return False
    if isinstance(err, Neo4jError | DriverError):
        return bool(err.is_retryable())
    return False


def with_retry[T](
    work: Callable[[], T],
    *,
    attempts: int | None = None,
    backoff_s: float | None = None,
    max_wait_s: float | None = None,
    stats: RetryStats | None = None,
    rng: random.Random | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Run `work`, retrying only on retryable errors (write conflicts), and return its result.

    `work` must be one transaction that is safe to repeat (idempotent, or guarded by a uniqueness
    constraint): a retryable neo4j `ServiceUnavailable` can follow a commit whose acknowledgement
    was lost, and the retry would then run the writes again.

    Full-jitter exponential backoff: before retry n the sleep is uniform(0, backoff_s * 2**(n-1)),
    clipped so the total sleep of this call never exceeds `max_wait_s`. After `attempts` tries or
    once the wait budget is spent it raises `RetryGaveUpError` chained from the last error.
    Non-retryable errors propagate unchanged on the first try. Unset arguments come from
    `[graph]` in settings.toml; `stats`, `rng` and `sleep` exist for observability and tests.
    """
    cfg = get_config().graph
    attempts = cfg.retry_attempts if attempts is None else attempts
    backoff_s = cfg.retry_backoff_s if backoff_s is None else backoff_s
    max_wait_s = cfg.retry_max_wait_s if max_wait_s is None else max_wait_s
    if attempts < 1:
        raise ValueError(f"attempts must be >= 1, got {attempts}")
    rng = rng if rng is not None else _JITTER_RNG
    waited = 0.0
    attempt = 1
    while True:
        try:
            return work()
        except Exception as err:
            if not is_retryable(err):
                raise
            budget = max_wait_s - waited
            if attempt >= attempts or budget <= 0:
                if stats is not None:
                    stats.gave_up += 1
                hit_attempts = attempt >= attempts
                gave_up = RetryGaveUpError(
                    attempts=attempt,
                    backoff_s=waited,
                    reason="attempts" if hit_attempts else "wait_cap",
                    limit=attempts if hit_attempts else max_wait_s,
                    last_error=err,
                )
                logger.error("%s", gave_up)
                raise gave_up from err
            delay = min(rng.uniform(0.0, backoff_s * 2 ** (attempt - 1)), budget)
            if stats is not None:
                stats.retries += 1
                stats.total_wait_s += delay
            logger.warning(
                "retryable error on attempt %d/%d, retrying in %.3f s: %s",
                attempt,
                attempts,
                delay,
                err,
            )
            sleep(delay)
            waited += delay
            attempt += 1
