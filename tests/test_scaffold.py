"""Config loads, schema is idempotent, every query file compiles against the schema."""

from __future__ import annotations

import pytest
import relate

from forecasttrail.config import get_config
from forecasttrail.graph import apply_schema, load_query, run_query
from tests.query_params import collect_params, merge_params

# Dummy values for every parameter used in queries/*.cypher (EXPLAIN only plans, never runs),
# merged from every tests/params_*.py (see tests/query_params.py).
PARAMS = collect_params()


def test_config_paths_are_absolute() -> None:
    cfg = get_config()
    assert cfg.paths.queries_dir.is_absolute()
    assert cfg.paths.committed_store.suffix == ".rl"


def test_schema_is_idempotent(mem: relate.Connection) -> None:
    assert apply_schema(mem, dims=3) > 0  # second run on the same store must not fail


def test_meta_counts_runs_on_empty_store(mem: relate.Connection) -> None:
    assert run_query(mem, "meta/counts") == []


QUERY_FILES = sorted(
    str(p.relative_to(get_config().paths.queries_dir).with_suffix(""))
    for p in get_config().paths.queries_dir.rglob("*.cypher")
    if p.parent.name != "schema"
)


@pytest.mark.parametrize("name", QUERY_FILES)
def test_query_file_compiles(mem: relate.Connection, name: str) -> None:
    mem.execute("EXPLAIN " + load_query(name), PARAMS).fetchall()


def test_params_merge_fails_loudly_on_conflicts() -> None:
    merged = merge_params(
        [("a", {"k": 1, "rows": [{"x": 1}]}), ("b", {"k": 1, "rows": [{"y": 2}]})]
    )
    assert merged == {"k": 1, "rows": [{"x": 1, "y": 2}]}  # equal values and new row keys merge
    with pytest.raises(ValueError, match=r"'k'.*a.*b"):
        merge_params([("a", {"k": 1}), ("b", {"k": 2})])
    with pytest.raises(ValueError, match="rows key 'x'"):
        merge_params([("a", {"rows": [{"x": 1}]}), ("b", {"rows": [{"x": 2}]})])


def test_params_modules_are_collected() -> None:
    assert "sku" in PARAMS and "rows" in PARAMS and len(PARAMS["rows"]) == 1
