"""Apply the graph schema (constraints and indexes) from queries/schema/schema.cypher.

The DDL file uses `{dims}` for the embedding size; everything else is literal Cypher.
Statements are idempotent (IF NOT EXISTS), so apply_schema can run on every build.
"""

from __future__ import annotations

import relate

from forecasttrail.config import get_config


def schema_statements(dims: int | None = None) -> list[str]:
    cfg = get_config()
    text = (cfg.paths.queries_dir / "schema" / "schema.cypher").read_text(encoding="utf-8")
    text = text.replace("{dims}", str(dims or cfg.embeddings.dimensions))
    lines = [ln for ln in text.splitlines() if not ln.strip().startswith("//")]
    return [stmt.strip() for stmt in "\n".join(lines).split(";") if stmt.strip()]


def apply_schema(conn: relate.Connection, dims: int | None = None) -> int:
    """Create all constraints and indexes. Returns the number of statements run."""
    statements = schema_statements(dims)
    for stmt in statements:
        conn.execute(stmt)
    return len(statements)
