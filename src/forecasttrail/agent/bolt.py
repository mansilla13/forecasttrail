"""Shared writes through `relate serve` (Bolt): the second-writer path (ADR-0001, design doc
"Concurrent writers").

A store has one embedded writer at most, so when the cycle runner and the override agent write
at the same time both go through `relate serve` with the official neo4j driver. Each unit of
work is one explicit transaction of named queries, run under graph.with_retry (retry only when
the error is retryable, jittered backoff, attempts from [graph]); a transaction that still fails
is counted as abandoned, never dropped silently.

Auth: `relate serve --auth USER:PASSWORD` or env RELATE_AUTH. USER is settings [agent]
bolt_user, PASSWORD is Secrets.ft_bolt_token (FT_BOLT_TOKEN in .env).
`python -m forecasttrail.agent.bolt auth` prints USER:PASSWORD for the Makefile `serve` target
(nothing when no token is set, so serve falls back to its generated token).
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, LiteralString, cast

import neo4j

from forecasttrail.config import get_config, get_secrets
from forecasttrail.graph import RetryGaveUpError, RetryStats, load_query, with_retry

Statement = tuple[str, dict[str, Any]]  # (query name, params)


def bolt_auth() -> tuple[str, str] | None:
    """(user, password) for `relate serve`, or None when FT_BOLT_TOKEN is not set."""
    token = get_secrets().ft_bolt_token
    return (get_config().agent.bolt_user, token) if token else None


def connect_bolt(uri: str | None = None, auth: tuple[str, str] | None = None) -> neo4j.Driver:
    """neo4j driver for `relate serve` (uri default: Secrets.ft_bolt_uri)."""
    auth = auth or bolt_auth()
    return neo4j.GraphDatabase.driver(
        uri or get_secrets().ft_bolt_uri, auth=neo4j.basic_auth(*auth) if auth else None
    )


def write_transaction(session: neo4j.Session, statements: Sequence[Statement]) -> list[list[dict]]:
    """Run named queries in one explicit transaction; commit, or roll back on any error."""
    with session.begin_transaction() as tx:
        out = [
            [r.data() for r in tx.run(cast(LiteralString, load_query(name)), params)]
            for name, params in statements
        ]
        tx.commit()
    return out


def read_query(
    driver: neo4j.Driver, name: str, params: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """One named read query over Bolt (auto-commit), rows as dicts."""
    records, _, _ = driver.execute_query(cast(LiteralString, load_query(name)), params or {})
    return [r.data() for r in records]


@dataclass
class WriteReport:
    committed: int = 0
    abandoned: int = 0  # transactions that still failed after with_retry gave up
    stats: RetryStats = field(default_factory=RetryStats)
    results: list[list[list[dict]]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "committed": self.committed,
            "abandoned": self.abandoned,
            "retries": self.stats.retries,
            "gave_up": self.stats.gave_up,
            "total_wait_s": round(self.stats.total_wait_s, 3),
        }


def run_writes(driver: neo4j.Driver, batches: Iterable[Sequence[Statement]]) -> WriteReport:
    """One transaction per batch under with_retry; count retries and abandoned transactions."""
    report = WriteReport()
    with driver.session() as session:
        for batch in batches:
            try:
                rows = with_retry(lambda b=batch: write_transaction(session, b), stats=report.stats)
            except RetryGaveUpError:
                report.abandoned += 1
                continue
            report.committed += 1
            report.results.append(rows)
    return report


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["auth"]:
        auth = bolt_auth()
        if auth:
            print(f"{auth[0]}:{auth[1]}")
        return 0
    print("usage: python -m forecasttrail.agent.bolt auth", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
