"""WP7: two writer processes through `relate serve` (Bolt) keep every graph invariant.

Needs the Relate CLI (`@pytest.mark.cli`). Run: `uv run pytest -m cli -k two_writer -s`.
Workload: tests/two_writer_workload.py (cycle runner + override agent, N transactions each,
graph.with_retry + RetryStats). Abandoned transactions are counted and fail the test.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, LiteralString

import neo4j
import pytest

from forecasttrail.config import ROOT, get_config
from tests.two_writer_workload import NEW_CYCLE, REASON, seed

pytestmark = pytest.mark.cli

N = 300  # transactions per writer
READY_TIMEOUT_S = 30.0
WRITER_TIMEOUT_S = 300.0


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def served_store(tmp_path: Path) -> Iterator[tuple[str, str]]:
    """`relate serve` on a seeded tmp store, Bolt on a free port, auth from a fresh token."""
    exe = shutil.which("relate")
    if exe is None:
        pytest.skip("Relate CLI not on PATH")
    store = seed(tmp_path / "store", N)
    port = _free_port()
    token = secrets.token_hex(16)
    user = get_config().agent.bolt_user
    log = (tmp_path / "serve.log").open("w")
    env = {**os.environ, "RELATE_AUTH": f"{user}:{token}"}  # same path as `make serve`
    proc = subprocess.Popen(
        [exe, "serve", "--database", str(store), "--bolt", str(port)],
        stdout=log,
        stderr=subprocess.STDOUT,
        env=env,
    )
    uri = f"bolt://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + READY_TIMEOUT_S
        while True:
            try:
                with neo4j.GraphDatabase.driver(uri, auth=(user, token)) as d:
                    d.verify_connectivity()
                break
            except Exception:
                if proc.poll() is not None or time.monotonic() > deadline:
                    log.flush()
                    pytest.fail(
                        f"relate serve did not start: {(tmp_path / 'serve.log').read_text()}"
                    )
                time.sleep(0.2)
        yield uri, token
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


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
