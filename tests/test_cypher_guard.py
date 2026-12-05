"""WP7a: run_cypher is read-only (tokenizer + EXPLAIN plan + read-only connection), capped
and time-limited."""

from __future__ import annotations

from pathlib import Path

import pytest
import relate

from forecasttrail.agent import tools
from forecasttrail.agent.cypher_guard import (
    CypherRejectedError,
    lexical_violations,
    plan_violations,
    tokenize,
)
from forecasttrail.agent.tools import CypherTimeoutError, ToolError
from forecasttrail.config import get_config
from forecasttrail.graph import open_store

WRITES = [
    "CREATE (:X)",
    "MERGE (p:Product {sku: 'Z'})",
    "MATCH (n) DELETE n",
    "MATCH (n) DETACH DELETE n",
    "MATCH (p:Product) SET p.price_band = 9",
    "MATCH (p:Product) REMOVE p.description",
    "LOAD CSV FROM 'file:///etc/passwd' AS row RETURN row",
    "MATCH (p:Product) FOREACH (x IN [1] | SET p.a = x)",
    "CALL { CREATE (:Y) } RETURN 1",
    "UNWIND [1] AS x CALL (x) { CREATE (:Q) } IN TRANSACTIONS RETURN x",
    "CREATE INDEX foo FOR (n:X) ON (n.a)",
    "CREATE CONSTRAINT c1 FOR (n:X) REQUIRE n.a IS UNIQUE",
    "DROP INDEX forecast_target_week",
    "CALL db.createLabel('X')",
    # case, comments and whitespace tricks
    "cReAtE (:X)",
    "MATCH (n)\n/* harmless? */ sEt n.a = 1",
    "MATCH (n) // comment\nDELETE n",
    "MATCH (n) RETURN n; CREATE (:Z)",
    "USE system SHOW DATABASES",
    "EXPLAIN MATCH (n) RETURN n",
    "PROFILE MATCH (n) RETURN n",
]

READS = [
    "MATCH (p:Product) RETURN p.sku AS sku ORDER BY sku",
    "RETURN 'CREATE (:X)' AS s",  # keyword inside a string literal
    'RETURN "DELETE" AS s // SET in a comment',
    "/* MERGE */ MATCH (c:Cycle) RETURN c.id",
    "MATCH (n) RETURN n.set AS s LIMIT 1",  # property key that is a keyword
    "MATCH (n:`Create`) RETURN count(n) AS n",  # quoted label
    "MATCH (n) RETURN count(n) AS n;",  # one trailing semicolon
    "CALL db.labels()",
]


def test_read_subquery_is_rejected_conservatively(rw_fixture: relate.Connection) -> None:
    """Relate 1.5.0 plans every CALL subquery as 'rw', so even a read-only one is refused."""
    query = (
        "MATCH (p:Product) CALL (p) { MATCH (p)-[:HAS_THEME]->(t) RETURN count(t) AS k } RETURN k"
    )
    assert lexical_violations(query) == []
    with pytest.raises(CypherRejectedError, match="query type 'rw'"):
        tools.run_cypher(rw_fixture, query)


@pytest.mark.parametrize("query", WRITES)
def test_run_cypher_rejects_writes(rw_fixture: relate.Connection, query: str) -> None:
    before = rw_fixture.execute("MATCH (n) RETURN count(n) AS n").fetchall()
    with pytest.raises(CypherRejectedError):
        tools.run_cypher(rw_fixture, query)
    assert rw_fixture.execute("MATCH (n) RETURN count(n) AS n").fetchall() == before


@pytest.mark.parametrize("query", READS)
def test_run_cypher_allows_reads(rw_fixture: relate.Connection, query: str) -> None:
    assert lexical_violations(query) == []
    tools.run_cypher(rw_fixture, query)


@pytest.mark.parametrize("query", [q for q in WRITES if not q.startswith(("EXPLAIN", "PROFILE"))])
def test_plan_check_alone_rejects_writes(rw_fixture: relate.Connection, query: str) -> None:
    """The EXPLAIN layer catches every write even if the tokenizer were bypassed."""
    assert plan_violations(rw_fixture, query)


def test_plan_check_accepts_reads(rw_fixture: relate.Connection) -> None:
    for query in READS:
        assert plan_violations(rw_fixture, query) == [], query


def test_tokenizer_drops_comments_and_strings() -> None:
    toks = tokenize("MATCH (n) // DELETE\n/* SET */ RETURN 'it''s' AS `we``ird`, \"a\\\"b\"")
    words = [t for k, t in toks if k == "word"]
    assert words == ["MATCH", "n", "RETURN", "AS"]
    assert ("name", "we`ird") in toks


@pytest.mark.parametrize("query", ["RETURN 'open", "MATCH (n) /* open", "RETURN `x", ""])
def test_malformed_queries_are_rejected(query: str) -> None:
    assert lexical_violations(query)


def test_row_cap_from_settings(rw_fixture: relate.Connection) -> None:
    cap = get_config().agent.row_cap
    out = tools.run_cypher(rw_fixture, "UNWIND range(1, 1000) AS x RETURN x")
    assert out.row_cap == cap and len(out.rows) == cap and out.truncated
    small = tools.run_cypher(rw_fixture, "UNWIND range(1, 3) AS x RETURN x", row_cap=5)
    assert [r["x"] for r in small.rows] == [1, 2, 3] and not small.truncated
    assert small.columns == ["x"]
    # an explicit cap (e.g. from a replay file) can tighten the setting, never loosen it
    big = tools.run_cypher(rw_fixture, "UNWIND range(1, 1000) AS x RETURN x", row_cap=cap * 10)
    assert big.row_cap == cap and len(big.rows) == cap and big.truncated


def test_statement_timeout(rw_fixture: relate.Connection) -> None:
    assert get_config().agent.statement_timeout_s == 5
    slow = "UNWIND range(1, 50000000) AS x WITH x WHERE x % 7 = 0 RETURN count(x) AS n"
    with pytest.raises(CypherTimeoutError, match="timeout"):
        tools.run_cypher(rw_fixture, slow, timeout_s=0.05)
    assert rw_fixture.statement_timeout is None  # restored; the connection stays usable
    assert tools.run_cypher(rw_fixture, "RETURN 1 AS one").rows == [{"one": 1}]


def test_results_are_json_friendly(ro_fixture: relate.Connection) -> None:
    out = tools.run_cypher(
        ro_fixture, "MATCH (p:Product {sku: '85123A'}) RETURN p, p.first_sale AS d"
    )
    row = out.rows[0]
    assert row["d"] == "2009-12-01"
    assert row["p"]["labels"] == ["Product"]
    assert row["p"]["properties"]["desc_emb"].startswith("<vector")


def test_read_only_connection_refuses_writes_that_pass_no_guard(fixture_store_path: Path) -> None:
    """Layer 3: the store connection itself is read-only (the planner agent / MCP setup)."""
    conn = open_store(fixture_store_path, read_only=True)
    try:
        with pytest.raises(relate.Error, match="read-only"):
            conn.execute("CREATE (:X)")
    finally:
        conn.close()


def test_in_memory_equivalent_rolls_back(rw_fixture: relate.Connection) -> None:
    """On ':memory:' run_cypher runs in a transaction that is always rolled back."""
    rw_fixture.autocommit = False
    with pytest.raises(ToolError, match="open transaction"):
        tools.run_cypher(rw_fixture, "RETURN 1")
    rw_fixture.rollback()
    rw_fixture.autocommit = True
    tools.run_cypher(rw_fixture, "MATCH (n) RETURN count(n) AS n")
    assert rw_fixture.autocommit
