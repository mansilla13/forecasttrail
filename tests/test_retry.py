"""Retry policy of graph.with_retry: retryable-only, jittered backoff, wait cap, observability.

No real sleeping: every test injects a fake `sleep` and a seeded RNG. Real two-writer concurrency
through `relate serve` is out of the default suite (WP7 adds the @cli two-writer test).
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable

import pytest
import relate
from neo4j.exceptions import ClientError, ServiceUnavailable, TransientError

from forecasttrail.config import GraphCfg, get_config
from forecasttrail.graph import RetryGaveUpError, RetryStats, is_retryable, with_retry
from forecasttrail.graph import connection as conn_mod


def _relate_error(retryable: bool) -> relate.Error:
    err = relate.Error("write-write conflict" if retryable else "syntax error")
    err.retryable = retryable  # type: ignore[attr-defined]
    return err


class FakeSleep:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def _failing(
    errors: list[BaseException], result: str = "ok"
) -> tuple[Callable[[], str], list[int]]:
    """Work that raises the given errors in order, then returns `result`."""
    calls = [0]

    def work() -> str:
        calls[0] += 1
        if errors:
            raise errors.pop(0)
        return result

    return work, calls


@pytest.mark.parametrize("k", [0, 1, 4])
def test_succeeds_after_k_retryable_failures(k: int) -> None:
    work, calls = _failing([_relate_error(True) for _ in range(k)])
    stats, sleep = RetryStats(), FakeSleep()
    out = with_retry(
        work,
        attempts=10,
        backoff_s=0.05,
        max_wait_s=5.0,
        stats=stats,
        rng=random.Random(1),
        sleep=sleep,
    )
    assert out == "ok"
    assert calls[0] == k + 1
    assert stats.retries == k and stats.gave_up == 0
    assert len(sleep.calls) == k
    assert stats.total_wait_s == pytest.approx(sum(sleep.calls))


def test_non_retryable_raises_immediately() -> None:
    err = _relate_error(False)
    work, calls = _failing([err])
    stats, sleep = RetryStats(), FakeSleep()
    with pytest.raises(relate.Error) as info:
        with_retry(work, attempts=10, stats=stats, rng=random.Random(1), sleep=sleep)
    assert info.value is err  # not wrapped in RetryGaveUpError
    assert type(info.value) is relate.Error
    assert calls[0] == 1
    assert stats == RetryStats()
    assert sleep.calls == []


def test_other_exceptions_are_not_retried() -> None:
    work, calls = _failing([ValueError("bug")])
    with pytest.raises(ValueError):
        with_retry(work, attempts=10, rng=random.Random(1), sleep=FakeSleep())
    assert calls[0] == 1


def test_gives_up_after_attempts(caplog: pytest.LogCaptureFixture) -> None:
    errors: list[BaseException] = [_relate_error(True) for _ in range(5)]
    last = errors[2]
    work, calls = _failing(errors)
    stats, sleep = RetryStats(), FakeSleep()
    with (
        caplog.at_level(logging.WARNING, logger="forecasttrail.graph"),
        pytest.raises(RetryGaveUpError) as info,
    ):
        with_retry(
            work,
            attempts=3,
            backoff_s=0.05,
            max_wait_s=100.0,
            stats=stats,
            rng=random.Random(2),
            sleep=sleep,
        )
    exc = info.value
    waited = sum(sleep.calls)
    assert len(sleep.calls) == 2
    assert exc.__cause__ is last and exc.last_error is last
    assert exc.attempts == 3 and exc.reason == "attempts"
    assert exc.backoff_s == pytest.approx(waited)
    expected = (
        f"gave up after 3 attempts and {waited:.2f} s of backoff "
        "(attempt limit 3 reached): write-write conflict"
    )
    assert str(exc) == expected
    assert calls[0] == 3
    assert stats.retries == 2 and stats.gave_up == 1
    records = [r for r in caplog.records if r.name == "forecasttrail.graph"]
    assert [r.levelno for r in records] == [logging.WARNING, logging.WARNING, logging.ERROR]
    assert records[-1].getMessage() == expected


@pytest.mark.parametrize("seed", range(20))
def test_total_wait_never_exceeds_cap(seed: int) -> None:
    cap = 0.3
    errors: list[BaseException] = [_relate_error(True) for _ in range(50)]
    originals = list(errors)
    work, calls = _failing(errors)
    stats, sleep = RetryStats(), FakeSleep()
    with pytest.raises(RetryGaveUpError) as info:
        with_retry(
            work,
            attempts=50,
            backoff_s=0.05,
            max_wait_s=cap,
            stats=stats,
            rng=random.Random(seed),
            sleep=sleep,
        )
    assert sum(sleep.calls) <= cap + 1e-12
    assert stats.total_wait_s <= cap + 1e-12
    assert stats.gave_up == 1
    assert calls[0] < 50  # the cap, not the attempt count, ended the call
    exc = info.value
    assert exc.reason == "wait_cap"
    assert exc.attempts == calls[0] == len(sleep.calls) + 1
    assert exc.__cause__ is originals[calls[0] - 1]


def test_wait_cap_message() -> None:
    work, calls = _failing([_relate_error(True) for _ in range(50)])
    sleep = FakeSleep()
    with pytest.raises(RetryGaveUpError) as info:
        with_retry(
            work,
            attempts=50,
            backoff_s=0.05,
            max_wait_s=0.3,
            rng=random.Random(4),
            sleep=sleep,
        )
    waited = sum(sleep.calls)
    assert waited == pytest.approx(0.3)  # the last sleep is clipped to the remaining budget
    assert str(info.value) == (
        f"gave up after {calls[0]} attempts and {waited:.2f} s of backoff "
        "(backoff cap 0.30 s reached): write-write conflict"
    )


def test_backoff_is_full_jitter_within_exponential_window() -> None:
    work, _ = _failing([_relate_error(True) for _ in range(6)])
    sleep = FakeSleep()
    with_retry(
        work, attempts=10, backoff_s=0.05, max_wait_s=100.0, rng=random.Random(3), sleep=sleep
    )
    for n, delay in enumerate(sleep.calls, start=1):
        assert 0.0 <= delay <= 0.05 * 2 ** (n - 1)
    # Same seed, same schedule: the RNG is the only source of randomness.
    work2, _ = _failing([_relate_error(True) for _ in range(6)])
    sleep2 = FakeSleep()
    with_retry(
        work2, attempts=10, backoff_s=0.05, max_wait_s=100.0, rng=random.Random(3), sleep=sleep2
    )
    assert sleep.calls == sleep2.calls


def test_global_random_state_untouched() -> None:
    random.seed(123)
    expected = random.random()
    random.seed(123)
    work, _ = _failing([_relate_error(True) for _ in range(3)])
    with_retry(work, attempts=10, sleep=FakeSleep())  # default private RNG
    assert random.random() == expected


def test_stats_accumulate_across_calls() -> None:
    stats = RetryStats()
    for k in (2, 3):
        work, _ = _failing([_relate_error(True) for _ in range(k)])
        with_retry(
            work,
            attempts=10,
            max_wait_s=100.0,
            stats=stats,
            rng=random.Random(0),
            sleep=FakeSleep(),
        )
    assert stats.retries == 5 and stats.gave_up == 0


def test_neo4j_retryable_errors_are_retried() -> None:
    errors: list[BaseException] = [TransientError(), ServiceUnavailable()]
    work, calls = _failing(errors)
    stats = RetryStats()
    assert (
        with_retry(work, attempts=10, stats=stats, rng=random.Random(0), sleep=FakeSleep()) == "ok"
    )
    assert calls[0] == 3 and stats.retries == 2


def test_neo4j_give_up_chains_original_error() -> None:
    errors: list[BaseException] = [TransientError(), TransientError()]
    last = errors[1]
    work, _ = _failing(errors)
    with pytest.raises(RetryGaveUpError) as info:
        with_retry(work, attempts=2, rng=random.Random(0), sleep=FakeSleep())
    assert info.value.__cause__ is last
    assert isinstance(info.value.__cause__, TransientError)
    assert info.value.__cause__.is_retryable()


def test_neo4j_non_retryable_error_raises_immediately() -> None:
    err = ClientError()
    assert not err.is_retryable()
    work, calls = _failing([err])
    stats = RetryStats()
    with pytest.raises(ClientError):
        with_retry(work, attempts=10, stats=stats, rng=random.Random(0), sleep=FakeSleep())
    assert calls[0] == 1 and stats.retries == 0


def test_is_retryable_classification() -> None:
    assert is_retryable(_relate_error(True))
    assert not is_retryable(_relate_error(False))
    assert not is_retryable(relate.Error("no attribute"))
    assert is_retryable(TransientError())
    assert not is_retryable(ClientError())
    assert not is_retryable(RuntimeError("x"))


def test_settings_define_graph_retry_policy() -> None:
    cfg = get_config().graph
    assert cfg.retry_attempts == 10
    assert cfg.retry_backoff_s == pytest.approx(0.05)
    assert cfg.retry_max_wait_s > 0


def test_defaults_come_from_config(monkeypatch: pytest.MonkeyPatch) -> None:
    base = get_config()
    fake = base.model_copy(
        update={"graph": GraphCfg(retry_attempts=4, retry_backoff_s=1.0, retry_max_wait_s=100.0)}
    )
    monkeypatch.setattr(conn_mod, "get_config", lambda: fake)
    work, calls = _failing([_relate_error(True) for _ in range(10)])
    sleep = FakeSleep()
    with pytest.raises(RetryGaveUpError):
        with_retry(work, rng=random.Random(5), sleep=sleep)
    assert calls[0] == 4  # attempts from config
    for n, delay in enumerate(sleep.calls, start=1):
        assert delay <= 1.0 * 2 ** (n - 1)  # backoff base from config

    # Cap from config: zero budget means no retries at all.
    zero = base.model_copy(
        update={"graph": GraphCfg(retry_attempts=4, retry_backoff_s=1.0, retry_max_wait_s=0.0)}
    )
    monkeypatch.setattr(conn_mod, "get_config", lambda: zero)
    work, calls = _failing([_relate_error(True)])
    with pytest.raises(RetryGaveUpError) as info:
        with_retry(work, rng=random.Random(5), sleep=FakeSleep())
    assert calls[0] == 1
    assert info.value.reason == "wait_cap" and info.value.backoff_s == 0.0


def test_explicit_arguments_override_config() -> None:
    work, calls = _failing([_relate_error(True) for _ in range(5)])
    with pytest.raises(RetryGaveUpError):
        with_retry(work, attempts=2, rng=random.Random(0), sleep=FakeSleep())
    assert calls[0] == 2


def test_attempts_must_be_positive() -> None:
    with pytest.raises(ValueError):
        with_retry(lambda: 1, attempts=0)
