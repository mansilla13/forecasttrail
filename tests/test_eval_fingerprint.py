"""`ft eval` never writes to the store it reads (owner, 2026-12-07).

Runs every implemented non-LLM experiment, as `ft eval` runs them by default (no API key), on a
built store with a valid clean-build record, with results and report written to a tmp dir (never
over eval/results or eval/report.md), then checks that the build record is still valid:
`clean_build_problems` hashes the store's data files, so any write by an experiment fails it.

Store: the working store (FT_STORE or settings), else the WP5.3 working store
`<tmp_stores>/lineage`, and only if it has a valid record; skipped otherwise. No build record is
ever created here. Marked `slow` (the full eval takes minutes): `make check-full` runs it,
`make check` does not.
"""

from __future__ import annotations

import io
import time
from pathlib import Path

import pytest
from rich.console import Console

from forecasttrail.config import get_config
from forecasttrail.graph.build_record import clean_build_problems
from forecasttrail.steps import BUILD_STEPS, EXPERIMENTS, EvalContext, result_path, write_report

CFG = get_config()
FALLBACK_STORE = "lineage"  # stores/tmp/lineage: the WP5.3 phase B working store


def _valid_store() -> Path:
    steps = BUILD_STEPS.names
    for store in (CFG.paths.working_store, CFG.paths.tmp_stores / FALLBACK_STORE):
        if (store / "manifest.json").is_file() and not clean_build_problems(store, steps):
            return store
    pytest.skip("no built store with a valid clean-build record (run `ft build --force`)")


@pytest.mark.slow
def test_full_eval_keeps_the_build_record_valid(tmp_path: Path) -> None:
    store = _valid_store()
    results = tmp_path / "results"
    results.mkdir()
    ctx = EvalContext(CFG, store.resolve(), results, Console(file=io.StringIO()))
    chosen = EXPERIMENTS.resolve(None, llm=False)
    assert chosen and not ({"e3b", "e3c"} & set(chosen))
    t0 = time.perf_counter()
    for name in chosen:
        df = EXPERIMENTS.get(name)(ctx)
        df.to_csv(result_path(results, name), index=False)
    report = write_report(results, tmp_path / "report.md")
    seconds = time.perf_counter() - t0
    assert report.is_file() and all(result_path(results, n).is_file() for n in chosen)
    assert clean_build_problems(store, BUILD_STEPS.names) == [], f"after {seconds:.0f} s"
    print(f"full eval ({', '.join(chosen)}) on {store}: {seconds:.1f} s")
