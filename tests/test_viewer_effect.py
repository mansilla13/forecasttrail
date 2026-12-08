"""WP8: the viewer's effect fields (ADR-0023): effect_cycle, on_displayed_forecast, joint_with.

- JSON side (pytest, fixture graph and `_evidence`): the fields the viewer reads, and how they
  relate to the explained cycles and the MOVED edges.
- JS side: app.js `effectText` read as text (like the other viewer tests in test_export.py) and,
  when `node` is on PATH, executed on the five label cases.
- `browser`-marked (excluded from `make check`; `make test-browser`): the page in headless
  Chromium on fixture JSON, and `forecasttrail.viewer_shots` on it.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import relate

from forecasttrail.agent.demo import TIMES
from forecasttrail.config import ROOT, get_config
from forecasttrail.explain import ChangeItem, ChangeReach, GroupedChange
from forecasttrail.graph.viewer_json import _evidence, build_viewer_data, write_viewer_data
from forecasttrail.viewer_shots import ShotError, page_checks, plan_frames

APP_JS = ROOT / "viewer" / "app.js"
HAS_NODE = shutil.which("node") is not None
DISPLAYED = "this forecast"
ENTERED = "the {cycle} forecast (where the change entered)"
JOINT = "together with {n} other change(s)"

# ---------------------------------------------------------------- JSON side


def test_viewer_json_effect_fields(fixture_graph: relate.Connection) -> None:
    """Each evidence row: effect_cycle = the change's booking cycle, on_displayed_forecast iff
    that is c2 (the displayed forecast's cycle), joint_with a count >= 0; a MOVED edge points at
    the effect_cycle forecast."""
    docs = build_viewer_data(fixture_graph, get_config())
    seen = 0
    for p in docs["paths.json"]["paths"]:
        nodes = {n["data"]["id"]: n["data"] for n in p["elements"]["nodes"]}
        moved = {e["data"]["source"]: e["data"]["target"] for e in p["elements"]["edges"]
                 if e["data"]["rel"] == "MOVED"}  # fmt: skip
        for e in p["evidence"]:
            assert e["effect_cycle"] == e["cycle"]
            assert e["on_displayed_forecast"] is (e["effect_cycle"] == p["c2"])
            assert isinstance(e["joint_with"], int) and e["joint_with"] >= 0
            if e["ratio"] is not None:
                assert nodes[moved[f"Change:{e['change']}"]]["cycle"] == e["effect_cycle"]
            seen += 1
    assert seen


@pytest.mark.parametrize(
    ("item", "c2", "displayed", "ratio"),
    [
        (ChangeItem("d", 0.2, "2011-W31", 0), "2011-W31", True, 1.25),
        (ChangeItem("d", 0.2, "2011-W30", 2), "2011-W31", False, 1.25),  # wide window, joint
        (ChangeItem("d", None, "2011-W31", 0), "2011-W31", True, None),  # no MOVED edge
    ],
)
def test_evidence_effect_fields(
    item: ChangeItem, c2: str, displayed: bool, ratio: float | None
) -> None:
    ch = {"id": "chg:x", "description": "d", "kind": "data_revision", "cycle": item.effect_cycle,
          "injected": True}  # fmt: skip
    via = (ChangeReach("rolling_4", 1.2, True), ChangeReach("sku_age", 1.3, False))
    ev = _evidence(ch, GroupedChange(item, via), c2)
    assert ev["drivers"] == [
        {"driver": "rolling_4", "factor": 1.2, "reads_changed_weeks": True},
        {"driver": "sku_age", "factor": 1.3, "reads_changed_weeks": False},
    ]
    assert ev["effect_cycle"] == item.effect_cycle
    assert ev["on_displayed_forecast"] is displayed
    assert ev["joint_with"] == item.joint_with
    assert ev["ratio"] == (None if ratio is None else pytest.approx(ratio))
    assert ev["simulated"] is True


# ---------------------------------------------------------------- JS side


def test_app_js_effect_labels() -> None:
    """effectText reads the three fields and renders both targets and the joint note."""
    js = APP_JS.read_text(encoding="utf-8")
    body = re.search(r"^function effectText\(e\) \{\n(.*?)^\}", js, re.S | re.M)
    assert body, "effectText missing from app.js"
    text = body.group(1)
    for field in ("e.on_displayed_forecast", "e.effect_cycle", "e.joint_with", "e.ratio"):
        assert field in text
    assert '"this forecast"' in text
    assert "forecast (where the change entered)" in text
    assert "together with ${esc(e.joint_with)} other change(s)" in text
    assert "effectText(e)" in js  # used by the evidence table in showPath


def _run_effect_text(cases: list[dict[str, Any]]) -> list[str]:
    """effectText (and esc) cut out of app.js and run in node on `cases`."""
    js = APP_JS.read_text(encoding="utf-8")
    funcs = [
        m.group(0)
        for name in ("esc", "effectText")
        if (m := re.search(rf"^function {name}\(.*?^\}}", js, re.S | re.M))
    ]
    assert len(funcs) == 2
    script = "\n".join(
        [*funcs, f"console.log(JSON.stringify({json.dumps(cases)}.map(effectText)));"]
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True, timeout=30
    )
    return json.loads(out.stdout)


@pytest.mark.skipif(not HAS_NODE, reason="node not on PATH")
def test_app_js_effect_text_runs() -> None:
    base = {"effect_cycle": "2011-W37", "on_displayed_forecast": True, "joint_with": 0}
    cases = [
        {**base, "ratio": 1.3706},
        {**base, "ratio": 1.25, "effect_cycle": "2011-W36", "on_displayed_forecast": False},
        {**base, "ratio": 0.8, "joint_with": 2},
        {**base, "ratio": None, "effect_cycle": "2011-W36", "on_displayed_forecast": False},
        {**base, "ratio": 1.1, "effect_cycle": "<b>", "on_displayed_forecast": False},
    ]
    entered = ENTERED.format(cycle="2011-W36")
    assert _run_effect_text(cases) == [
        f"moved {DISPLAYED} {TIMES}1.37",
        f"moved {entered} {TIMES}1.25",
        f"moved {DISPLAYED} {TIMES}0.80, {JOINT.format(n=2)} booked in that cycle",
        f"no measurable effect on {entered}",
        f"moved {ENTERED.format(cycle='&lt;b&gt;')} {TIMES}1.10",
    ]


# ---------------------------------------------------------------- shot planning (no browser)


def _shot_path() -> dict[str, Any]:
    shots = get_config().viewer.shots
    return {
        "sku": shots.sku, "week": shots.week, "c1": shots.cycle_from, "c2": shots.cycle_to,
        "evidence": [{"change": "chg:1", "ratio": 1.37, "on_displayed_forecast": True}],
        "overrides": [{"id": "ovr:1", "cycle": shots.override_cycle, "planner": "p",
                       "label": f"override from cycle {shots.override_cycle}: +20%"}],
    }  # fmt: skip


def test_plan_frames_checks_settings() -> None:
    shots = get_config().viewer.shots
    frames, a, b = plan_frames(_shot_path(), shots)
    assert frames[a].node == "Change:chg:1" and frames[b].node == "Override:ovr:1"
    assert any(f.edge == ("MOVED", "Change:chg:1") for f in frames)
    with pytest.raises(ShotError, match="settings say"):
        plan_frames({**_shot_path(), "c1": "1999-W01"}, shots)
    with pytest.raises(ShotError, match="no override"):
        plan_frames({**_shot_path(), "overrides": []}, shots)
    with pytest.raises(ShotError, match="no logged change"):
        plan_frames({**_shot_path(), "evidence": []}, shots)
    assert page_checks("", _shot_path(), shots)


# ---------------------------------------------------------------- browser (headless Chromium)


@pytest.fixture
def chromium() -> None:
    """Skip (never fail) on a machine without the playwright browser: a clean clone or CI.
    Installing it is a one-time download (`make browser`, owner OK)."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as pw:
        try:
            pw.chromium.launch().close()
        except sync_api.Error as err:
            if "Executable doesn't exist" not in str(err):
                raise
            pytest.skip("headless Chromium not installed (run `make browser` once)")


def _fixture_json(conn: relate.Connection, folder: Path, *, wide: bool) -> dict[str, Any]:
    """Fixture viewer JSON; with `wide`, the second path's change is rewritten to the wide-window,
    joint case (effect on the c1 forecast, 2 other changes). Planners and overrides are marked
    simulated, as every one in the real store is (the fixture's are not)."""
    docs = build_viewer_data(conn, get_config())
    paths = docs["paths.json"]["paths"]
    for p in paths:
        for n in p["elements"]["nodes"]:
            if n["data"]["kind"] in ("Override", "Planner"):
                n["data"]["simulated"] = True
    if wide:
        ev = paths[1]["evidence"][0]
        ev.update(effect_cycle=paths[1]["c1"], on_displayed_forecast=False, joint_with=2)
    write_viewer_data(docs, folder)
    return docs


@pytest.mark.browser
def test_viewer_renders_effect_labels(
    chromium: None, fixture_graph: relate.Connection, tmp_path: Path
) -> None:
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    from forecasttrail.viewer_shots import serve_viewer  # noqa: PLC0415

    docs = _fixture_json(fixture_graph, tmp_path, wide=True)
    first, second = docs["paths.json"]["paths"][:2]
    with serve_viewer(tmp_path) as url, sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.goto(url)
        page.wait_for_function("() => state.cy && state.cy.nodes().length > 0")
        texts = {}
        for p in (first, second):
            page.select_option("#sku", p["sku"])
            page.wait_for_function(
                "(sku) => document.querySelector('#summary h2').textContent.startsWith(sku)",
                arg=p["sku"],
            )
            texts[p["sku"]] = page.inner_text("#summary")
        assert not page.is_visible("#error")
        browser.close()
    assert f"moved {DISPLAYED} {TIMES}" in texts[first["sku"]]
    wide = texts[second["sku"]]
    assert ENTERED.format(cycle=second["c1"]) in wide and JOINT.format(n=2) in wide
    assert DISPLAYED not in wide
    for text in texts.values():
        assert "SIMULATED" in text
        assert "reached via" in text  # grouped by change: drivers marked by reads flag
        assert "reads the changed weeks" in text or "does not read the changed weeks" in text


@pytest.mark.browser
def test_viewer_shots_write_files(
    chromium: None, fixture_graph: relate.Connection, tmp_path: Path
) -> None:
    """viewer_shots on fixture JSON, settings pointed at a path with an other-cycle override."""
    from forecasttrail.viewer_shots import capture  # noqa: PLC0415

    docs = _fixture_json(fixture_graph, tmp_path / "data", wide=False)
    p, ovr = next(
        (p, o) for p in docs["paths.json"]["paths"] for o in p["overrides"]
        if not o["on_displayed_forecast"]
    )  # fmt: skip
    shots = get_config().viewer.shots.model_copy(
        update={"sku": p["sku"], "week": p["week"], "cycle_from": p["c1"], "cycle_to": p["c2"],
                "override_cycle": ovr["cycle"], "width": 800, "height": 600, "name": "t"}
    )  # fmt: skip
    out = capture(tmp_path / "data", tmp_path / "img", shots)
    assert {k: v.name for k, v in out.items()} == {"a": "t_a.png", "b": "t_b.png", "gif": "t.gif"}
    assert all(v.stat().st_size > 1000 for v in out.values())
