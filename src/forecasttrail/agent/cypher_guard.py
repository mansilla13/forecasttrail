"""Read-only guard for the `run_cypher` escape hatch (the only tool that runs LLM-written Cypher).

Three independent layers, each enough on its own for the common cases:

1. Lexical check (`lexical_violations`): a small Cypher tokenizer drops comments and string
   literals, keeps backtick-quoted names as names, and rejects write / admin keywords
   (CREATE, MERGE, DELETE, DETACH, SET, REMOVE, DROP, LOAD CSV, FOREACH, ...), any procedure
   CALL outside a read-only allowlist, `USE` (namespace switches), `EXPLAIN`/`PROFILE` and more
   than one statement. Words after `.`, `:` or `$` are property keys, labels or parameters, so
   `n.set`, `(:Create)` and `$delete` pass; a map key spelled like a keyword (`{set: 1}`) is
   rejected (a false positive is the safe side).
2. Plan check (`plan_violations`): Relate's `EXPLAIN` plans without running and reports
   `query_type` ('r' read, 'w' write, 'rw', 's' schema) plus the operator tree; only 'r' plans
   with no write / LOAD CSV / USE operator pass. This is the authoritative check: it sees what
   the engine would actually do, whatever the spelling.
3. Execution (in tools.run_cypher): the connection is opened `read_only=True` on a store path;
   on an in-memory store (tests), the documented equivalent is a transaction that is always
   rolled back. Row cap and statement timeout come from settings [agent].
"""

from __future__ import annotations

import re
from typing import Any

import relate

from forecasttrail.agent.errors import ToolError

# Words that start a write, schema or admin clause. Checked case-insensitively on bare words.
WRITE_KEYWORDS = frozenset(
    {
        "CREATE",
        "MERGE",
        "DELETE",
        "DETACH",
        "SET",
        "REMOVE",
        "DROP",
        "LOAD",
        "FOREACH",
        "ALTER",
        "RENAME",
        "GRANT",
        "DENY",
        "REVOKE",
        "TERMINATE",
        "START",
        "STOP",
        "ENABLE",
        "DEALLOCATE",
        "REALLOCATE",
    }
)
# Clauses the guard owns (it prefixes EXPLAIN itself) or that switch namespace.
OTHER_FORBIDDEN = frozenset({"USE", "EXPLAIN", "PROFILE"})
# Procedures a read-only query may CALL (introspection only). Everything else is rejected.
READ_PROCEDURES = frozenset(
    {
        "db.labels",
        "db.relationshiptypes",
        "db.propertykeys",
        "db.schema.visualization",
        "db.schema.nodetypeproperties",
        "db.schema.reltypeproperties",
    }
)
# Plan operators that write or reach outside the graph (prefix match on the operator name).
WRITE_OPERATOR_PREFIXES = (
    "Create",
    "Merge",
    "Set",
    "Remove",
    "Delete",
    "DetachDelete",
    "Drop",
    "Load",
    "Foreach",
    "Use",
)
READ_QUERY_TYPE = "r"

_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUMBER = re.compile(r"[0-9][0-9A-Za-z_.]*")


class CypherRejectedError(ToolError):
    """The query is not a single read-only statement; `reasons` lists why."""

    def __init__(self, reasons: list[str]) -> None:
        self.reasons = reasons
        super().__init__("run_cypher accepts one read-only query only: " + "; ".join(reasons))


def tokenize(query: str) -> list[tuple[str, str]]:  # noqa: PLR0912 - a lexer branches per token kind
    """Cypher tokens as (kind, text): kind is 'word', 'name' (backtick-quoted), 'string',
    'number' or 'punct'. Comments and whitespace are dropped.

    Raises CypherRejectedError on an unterminated string, quoted name or block comment.
    """
    tokens: list[tuple[str, str]] = []
    i, n = 0, len(query)
    while i < n:
        ch = query[i]
        if ch.isspace():
            i += 1
        elif query.startswith("//", i):
            end = query.find("\n", i)
            i = n if end < 0 else end + 1
        elif query.startswith("/*", i):
            end = query.find("*/", i + 2)
            if end < 0:
                raise CypherRejectedError(["unterminated block comment"])
            i = end + 2
        elif ch in "'\"":
            j = i + 1
            while j < n and query[j] != ch:
                j += 2 if query[j] == "\\" else 1
            if j >= n:
                raise CypherRejectedError(["unterminated string literal"])
            tokens.append(("string", query[i + 1 : j]))
            i = j + 1
        elif ch == "`":
            j = i + 1
            while True:
                j = query.find("`", j)
                if j < 0:
                    raise CypherRejectedError(["unterminated quoted name"])
                if query.startswith("``", j):  # escaped backtick inside the name
                    j += 2
                    continue
                break
            tokens.append(("name", query[i + 1 : j].replace("``", "`")))
            i = j + 1
        elif m := _WORD.match(query, i):
            tokens.append(("word", m.group()))
            i = m.end()
        elif m := _NUMBER.match(query, i):
            tokens.append(("number", m.group()))
            i = m.end()
        else:
            tokens.append(("punct", ch))
            i += 1
    return tokens


def lexical_violations(query: str) -> list[str]:
    """Reasons the query text is not a single read-only statement (empty list = passes)."""
    try:
        tokens = tokenize(query)
    except CypherRejectedError as err:
        return err.reasons
    if not tokens:
        return ["empty query"]
    reasons: list[str] = []
    for idx, (kind, text) in enumerate(tokens):
        prev = tokens[idx - 1][1] if idx > 0 and tokens[idx - 1][0] == "punct" else ""
        if kind == "punct" and text == ";" and idx != len(tokens) - 1:
            reasons.append("more than one statement")
        if kind != "word" or prev in {".", ":", "$"}:
            continue
        word = text.upper()
        if word in WRITE_KEYWORDS:
            reasons.append(f"write clause {word}")
        elif word in OTHER_FORBIDDEN:
            reasons.append(f"clause {word} is not allowed")
        elif word == "CALL":
            proc = _procedure_name(tokens, idx + 1)
            if proc is not None and proc.lower() not in READ_PROCEDURES:
                reasons.append(f"procedure {proc} is not on the read-only allowlist")
    return list(dict.fromkeys(reasons))


def _procedure_name(tokens: list[tuple[str, str]], start: int) -> str | None:
    """Dotted procedure name after CALL, or None for a subquery `CALL {` / `CALL (`."""
    parts: list[str] = []
    i = start
    while i < len(tokens) and tokens[i][0] in {"word", "name"}:
        parts.append(tokens[i][1])
        if i + 1 < len(tokens) and tokens[i + 1] == ("punct", "."):
            i += 2
            continue
        break
    return ".".join(parts) if parts else None


def plan_operators(plan: dict[str, Any] | None) -> list[str]:
    """Operator names of a relate.plan/v1 tree, depth first."""
    if not plan:
        return []
    out: list[str] = []
    stack = [plan["root"]]
    while stack:
        node = stack.pop()
        out.append(str(node["operator"]))
        stack.extend(node.get("children") or [])
    return out


def plan_violations(conn: relate.Connection, query: str) -> list[str]:
    """Reasons Relate's EXPLAIN plan is not read-only (empty list = passes).

    EXPLAIN plans the statement without running it, so this is safe on any connection.
    """
    try:
        summary = conn.execute("EXPLAIN " + query).consume()
    except relate.Error as err:
        return [f"does not compile: {str(err).splitlines()[0]}"]
    reasons: list[str] = []
    if summary.query_type != READ_QUERY_TYPE:
        reasons.append(f"query type {summary.query_type!r} is not read-only")
    plan = summary.plan if isinstance(summary.plan, dict) else None
    for op in plan_operators(plan):
        if op.startswith(WRITE_OPERATOR_PREFIXES):
            reasons.append(f"plan operator {op}")
    return list(dict.fromkeys(reasons))


def check_read_only(conn: relate.Connection, query: str) -> None:
    """Raise CypherRejectedError unless the query passes the lexical and the plan check."""
    reasons = lexical_violations(query)
    if reasons:  # don't even plan a query whose text is already rejected
        raise CypherRejectedError(reasons)
    reasons = plan_violations(conn, query)
    if reasons:
        raise CypherRejectedError(reasons)
