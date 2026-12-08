"""The README's Neo4j Browser section: queries stay in sync with the repo and reference real files."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
SECTION = README[README.index("## Explore the full graph in Neo4j Browser") :]
SECTION = SECTION[: SECTION.index("\n## ", 1)]


def _cypher_blocks() -> list[str]:
    return [b.strip() for b in re.findall(r"```cypher\n(.*?)```", SECTION, re.S)]


def _strip_comments(text: str) -> str:
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("//")).strip()


def test_fva_query_matches_the_query_file() -> None:
    query = _strip_comments((ROOT / "queries" / "fva" / "by_planner.cypher").read_text())
    assert query in _cypher_blocks()


def test_path_query_keeps_only_changes_that_moved_the_forecast() -> None:
    path = next(b for b in _cypher_blocks() if "DRIVEN_BY" in b)
    assert "MATCH m = (c)-[:MOVED]->(f)" in path
    assert "OPTIONAL MATCH m" not in path


def test_images_exist_and_no_password_is_published() -> None:
    for img in re.findall(r"\]\((docs/img/[^)]+)\)", SECTION):
        assert (ROOT / img).is_file(), img
    assert "--auth neo4j:<choose-a-password>" in SECTION
    assert set(re.findall(r"--auth neo4j:(\S+)", README)) == {"<choose-a-password>"}
    assert "--read-only" in SECTION
    assert "apoc.meta.stats" in SECTION
