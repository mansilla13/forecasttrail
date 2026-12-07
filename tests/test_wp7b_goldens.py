"""WP7b: goldens of the agent queries on the built full store (skipped without one)."""

from __future__ import annotations

import json

import pytest
import relate

from forecasttrail.graph import run_query
from tests.goldens_wp7b import CASES, compute, golden_path


@pytest.mark.parametrize("name", sorted(CASES))
def test_built_store_agent_goldens(built_store: relate.Connection, name: str) -> None:
    if (
        not run_query(built_store, "agent/list_cycles")
        or not run_query(built_store, "agent/check_cold_start")[0]["forecasts"]
    ):
        pytest.skip("the built store has no cycles or no cold-start forecasts (full build needed)")
    want = json.loads(golden_path(name).read_text(encoding="utf-8"))
    got = json.loads(json.dumps(compute(built_store, name), sort_keys=True))
    assert got == want


def test_golden_files_end_with_a_newline() -> None:
    for name in CASES:
        assert golden_path(name).read_text(encoding="utf-8").endswith("}\n")
