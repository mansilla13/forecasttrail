"""WP7: two writer processes through `relate serve` (Bolt) keep every graph invariant.

Needs the Relate CLI (`@pytest.mark.cli`). Run: `uv run pytest -m cli -k two_writer -s`.
Workload: tests/two_writer_workload.py (cycle runner + override agent, N transactions each,
graph.with_retry + RetryStats). Abandoned transactions are counted and fail the test.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, LiteralString

import neo4j
import pytest

from forecasttrail.agent.serve import relate_cli, serve_store
from forecasttrail.config import ROOT, get_config
from tests.two_writer_workload import NEW_CYCLE, REASON, seed

pytestmark = pytest.mark.cli

N = 300  # transactions per writer
READY_TIMEOUT_S = 30.0
WRITER_TIMEOUT_S = 300.0


@pytest.fixture
def served_store(tmp_path: Path) -> Iterator[tuple[str, str]]:
    """`relate serve` on a seeded tmp store (agent/serve.serve_store: free port, fresh token)."""
    if relate_cli() is None:
        pytest.skip("Relate CLI not on PATH")
    store = seed(tmp_path / "store", N)
    with serve_store(store, tmp_path / "serve.log", ready_timeout_s=READY_TIMEOUT_S) as served:
        yield served.uri, served.token


def _one(driver: neo4j.Driver, query: LiteralString, **params: Any) -> dict[str, Any]:
    records, _, _ = driver.execute_query(query, params)
    return records[0].data()


@pytest.mark.parametrize("hot", ["", "hot-run"], ids=["disjoint", "hot_counter"])
def test_two_writer_invariants(served_store: tuple[str, str], hot: str) -> None:
    uri, token = served_store
    env = {**os.environ, "FT_BOLT_TOKEN": token, "PYTHONPATH": str(ROOT)}
    if hot:  # create the shared node first (no uniqueness constraint on WriterRun)
        with neo4j.GraphDatabase.driver(uri, auth=(get_config().agent.bolt_user, token)) as d:
            d.execute_query("CREATE (:WriterRun {id: $run, commits: 0})", {"run": hot})
    start_at = time.time() + 2.0
    procs = [
        subprocess.Popen(
            [
                sys.executable,
                "-m",
                "tests.two_writer_workload",
                "--role",
                role,
                "--n",
                str(N),
                "--uri",
                uri,
                "--start-at",
                str(start_at),
                "--hot",
                hot,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            cwd=ROOT,
        )
        for role in ("cycle", "override")
    ]
    reports = {}
    for p in procs:
        out, err = p.communicate(timeout=WRITER_TIMEOUT_S)
        assert p.returncode == 0, err
        report = json.loads(out.strip().splitlines()[-1])
        reports[report["role"]] = report
    retries = sum(r["retries"] for r in reports.values())
    print(
        f"\n[{hot or 'disjoint'}] conflicts retried: {retries} "
        f"(cycle {reports['cycle']['retries']}, override {reports['override']['retries']}); "
        f"abandoned: {sum(r['abandoned'] for r in reports.values())}"
    )

    # nothing abandoned: every transaction committed (after retries)
    for r in reports.values():
        assert r["abandoned"] == 0 and r["gave_up"] == 0, r
        assert r["committed"] == N, r

    with neo4j.GraphDatabase.driver(uri, auth=(get_config().agent.bolt_user, token)) as d:
        # no duplicate Forecast.id; all new forecasts present
        f = _one(d, "MATCH (f:Forecast) RETURN count(f) AS n, count(DISTINCT f.id) AS ids")
        assert f["n"] == f["ids"]
        new = _one(
            d,
            "MATCH (f:Forecast {cycle: $c}) WHERE f.sku STARTS WITH 'TW' RETURN count(f) AS n",
            c=NEW_CYCLE,
        )
        assert new["n"] == N
        # statistical: exactly one IN_CYCLE; cold-start: none
        bad = _one(
            d,
            "MATCH (f:Forecast {kind: 'statistical'}) OPTIONAL MATCH (f)-[r:IN_CYCLE]->(:Cycle) "
            "WITH f, count(r) AS k WHERE k <> 1 RETURN count(f) AS n",
        )
        assert bad["n"] == 0
        cold = _one(
            d,
            "MATCH (f:Forecast {kind: 'cold_start'}) OPTIONAL MATCH (f)-[r:IN_CYCLE]->() "
            "RETURN count(DISTINCT f) AS n, count(r) AS in_cycle",
        )
        assert cold["in_cycle"] == 0 and cold["n"] == 2 + N // 10  # fixture has 2
        # every new forecast revises exactly one previous forecast
        rev = _one(
            d,
            "MATCH (f:Forecast {cycle: $c}) OPTIONAL MATCH (f)-[r:REVISES]->() "
            "WITH f, count(r) AS k WHERE k <> 1 RETURN count(f) AS n",
            c=NEW_CYCLE,
        )
        assert rev["n"] == 0
        # overrides: exactly the committed ones, each with one ADJUSTS and one MADE
        recs, _, _ = d.execute_query(
            "MATCH (o:Override {reason: $reason}) RETURN o.id AS id", {"reason": REASON}
        )
        ids = [r["id"] for r in recs]
        assert sorted(ids) == sorted(reports["override"]["ids"])
        assert len(ids) == len(set(ids)) == N
        edges = _one(
            d,
            "MATCH (o:Override) OPTIONAL MATCH (o)-[a:ADJUSTS]->(:Forecast) WITH o, count(a) AS a "
            "OPTIONAL MATCH (:Planner)-[m:MADE]->(o) WITH o, a, count(m) AS m "
            "WHERE a <> 1 OR m <> 1 RETURN count(o) AS n",
        )
        assert edges["n"] == 0
        if hot:  # no lost update on the shared counter
            run = _one(
                d,
                "MATCH (r:WriterRun {id: $run}) RETURN count(r) AS nodes, sum(r.commits) AS c",
                run=hot,
            )
            print(f"WriterRun nodes {run['nodes']}, commits {run['c']}")
            assert run == {"nodes": 1, "c": 2 * N}


def test_ft_writers_on_the_built_store(tmp_path: Path) -> None:
    """`make writers` end to end on a scratch copy of the working store (FT_STORE): the next
    cycle and the simulated persona overrides through relate serve, every invariant holds."""
    from forecasttrail.agent.writers import landed_counts, run_demo  # noqa: PLC0415

    if relate_cli() is None:
        pytest.skip("Relate CLI not on PATH")
    cfg = get_config()
    source = cfg.paths.working_store
    if not (source / "manifest.json").is_file():
        pytest.skip(f"no built store at {source}")
    scratch = cfg.paths.tmp_stores / f"writers-test-{os.getpid()}"
    cfg = cfg.model_copy(
        update={"writers": cfg.writers.model_copy(update={"scratch_store": scratch})}
    )
    from forecasttrail.graph.build_record import fingerprint  # noqa: PLC0415

    before = fingerprint(source)
    try:
        result = run_demo(source, cfg, log=lambda *_: None)
    finally:
        import shutil  # noqa: PLC0415

        shutil.rmtree(scratch, ignore_errors=True)
    print(f"\n[writers] {result.reports} landed {landed_counts(result)}")
    assert result.ok, result.failures
    assert result.reports["cycle"]["committed"] == len(result.plan.cycle_batches)
    assert result.reports["override"]["committed"] == len(result.plan.override_batches)
    assert fingerprint(source) == before  # the source store is never written
