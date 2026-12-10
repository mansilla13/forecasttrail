"""fva_report's CIs on the built store equal the FVA table of eval/report.md (store test).

Run alone: FT_STORE=<store> uv run pytest tests/test_fva_ci.py (skipped without a built store
with the simulation step). The tool reads fva/override_errors; `ft eval fva` builds the same
per-override errors from sim/overrides + sim/statistical_forecasts. Both resample in override id
order through agent.tools.with_fva_cis, so the CIs agree to float precision.
"""

from __future__ import annotations

import re

import pandas as pd
import pytest
import relate

from forecasttrail.agent import tools
from forecasttrail.config import get_config
from forecasttrail.experiments.fva import override_errors
from forecasttrail.graph import run_query

REPORT_ROW = re.compile(
    r"^\| (planner|reason) \| (.+?) \| (\d+) \| [\d.]+ \| [\d.]+ \| "
    r"(-?[\d.]+) \[(-?[\d.]+), (-?[\d.]+)\] \|",
    re.M,
)


def _needs_overrides(conn: relate.Connection) -> None:
    if not run_query(conn, "fva/by_planner"):
        pytest.skip("no simulation in the built store (run `ft build --step simulation`)")


@pytest.mark.parametrize("group_by", ["planner", "reason"])
def test_fva_report_cis_match_the_eval_report(
    built_store: relate.Connection, group_by: str
) -> None:
    _needs_overrides(built_store)
    out = tools.fva_report(built_store, group_by)  # type: ignore[arg-type]
    results = get_config().paths.eval_dir  # eval/results
    csv = pd.read_csv(results / "fva.csv").query("group_by == @group_by")
    want = {str(r["group"]): r for r in csv.to_dict("records")}
    assert [r.group for r in out.rows] == list(csv["group"])  # same rows, same order
    for r in out.rows:
        w = want[r.group]
        assert (r.n, r.fva) == (w["n"], pytest.approx(w["fva"], abs=1e-9))
        assert r.fva_lo == pytest.approx(w["fva_lo"], abs=1e-9)
        assert r.fva_hi == pytest.approx(w["fva_hi"], abs=1e-9)
    report = (results.parent / "report.md").read_text(encoding="utf-8")
    table = {m[1]: m for m in REPORT_ROW.findall(report) if m[0] == group_by}
    assert set(table) == {r.group for r in out.rows}
    for r in out.rows:
        assert r.fva_lo is not None and r.fva_hi is not None
        _, _, n, fva, lo, hi = table[r.group]
        assert (r.n, f"{r.fva:.2f}", f"{r.fva_lo:.2f}", f"{r.fva_hi:.2f}") == (int(n), fva, lo, hi)


def test_fva_report_verdicts_on_the_store(built_store: relate.Connection) -> None:
    """The three heuristic personas did not help (CI includes 0); informed_planner helped."""
    _needs_overrides(built_store)
    got = {r.group: r.verdict for r in tools.fva_report(built_store, "planner").rows}
    assert got == {
        "christmas_booster": "did not help (CI includes 0)",
        "stockout_fixer": "did not help (CI includes 0)",
        "random_tweaker": "did not help (CI includes 0)",
        "informed_planner": "helped",
    }


def test_override_errors_query_matches_the_eval_inputs(built_store: relate.Connection) -> None:
    """fva/override_errors = the experiment's errors from the sim queries, row by row (id order)."""
    _needs_overrides(built_store)
    got = pd.DataFrame(run_query(built_store, "fva/override_errors"))
    want = override_errors(
        pd.DataFrame(run_query(built_store, "sim/overrides")),
        pd.DataFrame(run_query(built_store, "sim/statistical_forecasts")),
    )
    cols = ["id", "planner", "reason", "err_model", "err_final"]
    pd.testing.assert_frame_equal(got[cols], want[cols], check_exact=False, atol=1e-9)
