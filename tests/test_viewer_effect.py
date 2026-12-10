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
from forecasttrail.fmt import fixed, round_half_away
from forecasttrail.graph.viewer_json import _evidence, build_viewer_data, write_viewer_data
from forecasttrail.viewer_shots import (
    OVERLAP_JS,
    ShotError,
    captions,
    fva_words,
    page_checks,
    plan_frames,
)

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
    """effectText (with esc and the rounding helpers) cut out of app.js and run in node on `cases`."""
    js = APP_JS.read_text(encoding="utf-8")
    funcs = [
        m.group(0)
        for name in ("esc", "effectText")
        if (m := re.search(rf"^function {name}\(.*?^\}}", js, re.S | re.M))
    ]
    assert len(funcs) == 2
    helpers = [  # the shared rounding rule effectText formats the ratio with
        m.group(0)
        for pat in (
            r"^function roundHalfAway\(.*?^\}",
            r"^const fmtFixed.*?;$",
            r"^const fmtRatio.*?;$",
        )
        if (m := re.search(pat, js, re.S | re.M))
    ]
    assert len(helpers) == 3
    funcs = [*helpers, *funcs]
    script = "\n".join(
        [*funcs, f"console.log(JSON.stringify({json.dumps(cases)}.map(effectText)));"]
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True, timeout=30
    )
    return json.loads(out.stdout)


_JS_HELPERS = (
    r"^const FVA_VERDICT.*?;$", r"^const MINUS.*?;$", r"^const PLAIN_DRIVER.*?;$",
    r"^function roundHalfAway\(.*?^\}", r"^const fmtFixed.*?;$", r"^const fmtRatio.*?;$",
    r"^const fmtFactor.*?;$", r"^const plainDriver.*?;$", r"^const plainWeek.*?;$",
    r"^function fmtFva\(.*?^\}", r"^function plainForecast\(.*?^\}",
    r"^function plainPlanner\(.*?^\}",
)  # fmt: skip

# .x5 cases: exact in binary (expected by hand) and decimal ones (JS must equal Python)
_HALF_CASES = [(0.5, 0, 1.0), (-0.5, 0, -1.0), (2.5, 0, 3.0), (-2.5, 0, -3.0), (14.5, 0, 15.0),
               (-15.5, 0, -16.0), (1.25, 1, 1.3), (-1.25, 1, -1.3), (0.125, 2, 0.13),
               (-0.375, 2, -0.38)]  # fmt: skip
_DECIMAL_HALVES = [(15.15, 1), (-15.15, 1), (1.005, 2), (1.375, 2), (-15.05, 1), (2.675, 2)]


def _node(js_parts: list[str], expr: str) -> Any:
    script = "\n".join([*js_parts, f"console.log(JSON.stringify({expr}));"])
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_fmt_fixed() -> None:
    """fixed: the shared rule plus sign / thousands options (CLI demo tables)."""
    assert fixed(2.5, 0) == "3" and fixed(-0.125, 2) == "-0.13"
    assert fixed(1234.25, 1, sep=True) == "1,234.3" and fixed(0.05, 1, sign=True) == "+0.1"


def test_demo_uses_shared_rounding() -> None:
    """The CLI demo rounds halves away from zero (forecasttrail.fmt), not format()'s half-even:
    exact binary halves 6.25 and 1.125."""
    from forecasttrail.agent.demo import effect_text, pct  # noqa: PLC0415

    assert format(6.25, ".1f") == "6.2"  # what the demo printed before
    assert pct(1.0625) == "+6.3%"
    assert f"{TIMES}1.13 (+12.5%)" in effect_text(1.125)


def test_round_half_away_python() -> None:
    """Python side of the shared rule: half away from zero, not round()'s half to even."""
    for x, d, want in _HALF_CASES:
        assert round_half_away(x, d) == want, (x, d)
    assert round(2.5) == 2 and round_half_away(2.5) == 3  # why round() is not used


@pytest.mark.skipif(not HAS_NODE, reason="node not on PATH")
def test_round_half_away_js_matches_python() -> None:
    """app.js roundHalfAway gives the same values as viewer_shots.round_half_away on .x5 inputs."""
    js = APP_JS.read_text(encoding="utf-8")
    fn = re.search(r"^function roundHalfAway\(.*?^\}", js, re.S | re.M)
    assert fn
    cases = [(x, d) for x, d, _ in _HALF_CASES] + _DECIMAL_HALVES
    got = _node([fn.group(0)], f"{json.dumps(cases)}.map(([x, d]) => roundHalfAway(x, d))")
    assert got == [round_half_away(x, d) for x, d in cases]
    assert got[: len(_HALF_CASES)] == [w for _, _, w in _HALF_CASES]


@pytest.mark.skipif(not HAS_NODE, reason="node not on PATH")
def test_app_js_panel_formatting() -> None:
    """fmtFactor, fmtFva (number from the JSON + verdict by sign) and plainForecast, run in node."""
    js = APP_JS.read_text(encoding="utf-8")
    parts = [m.group(0) for pat in _JS_HELPERS if (m := re.search(pat, js, re.S | re.M))]
    assert len(parts) == len(_JS_HELPERS)
    calls = (
        '[fmtFactor(1.3325), fmtFva(-15.1266), fmtFva(3.04), fmtFva(0.04), plainDriver("OTHER"),'
        ' plainForecast("22139:2011-W37:2011-W40"), fmtFva(-0.05), fmtFactor(1.125),'
        ' plainPlanner("christmas_booster", true)]'
    )
    assert _node(parts, calls) == [
        f"{TIMES}1.33",
        "\u221215.1 units: override hurt",
        "+3.0 units: override helped",
        "0.0 units: override had no effect",
        "other drivers (combined)",
        "forecast made in W37 for W40",
        "\u22120.1 units: override hurt",
        f"{TIMES}1.13",
        "Christmas booster (simulated)",
    ]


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
        "evidence": [{"change": "chg:1", "ratio": 1.3706, "on_displayed_forecast": True}],
        "overrides": [{"id": "ovr:1", "cycle": shots.override_cycle, "planner": "p", "fva": -15.1266,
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


def test_captions_numbers_from_json() -> None:
    """Shot (a)/(b) captions take the MOVED ratio and -round(FVA) from the JSON, not the template."""
    shots = get_config().viewer.shots
    frames, a, b = plan_frames(_shot_path(), shots)
    text = captions(_shot_path(), shots)
    assert set(text) == {f.label for f in frames}
    assert text[frames[a].label] == f"1. A simulated late order moved this forecast {TIMES}1.37"
    assert text[frames[b].label] == "2. A simulated planner override cost 15 units"
    other = _shot_path()
    other["evidence"][0]["ratio"] = 0.8149
    other["overrides"][0]["fva"] = -3.6
    text = captions(other, shots)
    assert text[frames[a].label].endswith(f"{TIMES}0.81")
    assert text[frames[b].label] == "2. A simulated planner override cost 4 units"
    other["overrides"][0]["fva"] = 7.5  # positive: added; .5 rounds away from zero
    assert captions(other, shots)[frames[b].label] == (
        "2. A simulated planner override added 8 units"
    )
    bad = shots.model_copy(update={"captions": {"path": "{nope}"}})
    with pytest.raises(ShotError, match="lacks"):
        captions(_shot_path(), bad)


def test_fva_words_by_sign() -> None:
    """Negative FVA: "cost", positive: "added", whole units half away from zero; zero or missing
    refuses to caption."""
    shots = get_config().viewer.shots
    assert fva_words(-15.1266, shots) == ("cost", 15)
    assert fva_words(-14.5, shots) == ("cost", 15)
    assert fva_words(2.5, shots) == ("added", 3)
    assert fva_words(0.6, shots) == ("added", 1)
    for bad in (None, 0.0, 0.49, -0.49):
        with pytest.raises(ShotError, match="no caption"):
            fva_words(bad, shots)
    zero = _shot_path()
    zero["overrides"][0]["fva"] = 0.0
    with pytest.raises(ShotError, match="rounds to 0"):
        captions(zero, shots)
    missing = _shot_path()
    del missing["overrides"][0]["fva"]
    with pytest.raises(ShotError, match="no FVA"):
        captions(missing, shots)


def test_captions_on_committed_viewer_json() -> None:
    """The README frames' captions, computed from the committed viewer/data JSON."""
    shots = get_config().viewer.shots
    doc = json.loads((get_config().paths.viewer_data / "paths.json").read_text(encoding="utf-8"))
    path = next(p for p in doc["paths"] if p["sku"] == shots.sku)
    frames, a, b = plan_frames(path, shots)
    text = captions(path, shots)
    assert text[frames[a].label] == f"1. A simulated late order moved this forecast {TIMES}1.37"
    assert text[frames[b].label] == "2. A simulated planner override cost 15 units"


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
        assert "\u2713 reads changed weeks" in text or "\u2717 doesn't" in text


_DEFAULT_VIEW_JS = """() => state.cy.nodes().map((n) => [n.data("name"), n.classes()[0]])"""
_SHOW_ALL_JS = """(on) => {
  const box = document.getElementById("show-all");
  box.checked = on;
  box.dispatchEvent(new Event("change"));
}"""


@pytest.mark.browser
def test_viewer_node_labels_do_not_overlap(chromium: None) -> None:
    """Default view (explanation subgraph) and full view ("Show all drivers and cycles") of the
    [viewer.shots] path, rendered from the committed viewer JSON at two sizes: every node + label
    box is disjoint from every other. The default view holds exactly the explanation subgraph."""
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    from forecasttrail.viewer_shots import serve_viewer  # noqa: PLC0415

    shots = get_config().viewer.shots
    hits, views = {}, {}
    with serve_viewer(get_config().paths.viewer_data) as url, sync_playwright() as pw:
        browser = pw.chromium.launch()
        for width, height in ((shots.width, shots.height), (1024, 700)):
            page = browser.new_page(viewport={"width": width, "height": height})
            page.goto(url)
            page.wait_for_function("() => state.cy && state.cy.nodes().length > 0")
            page.select_option("#sku", shots.sku)
            page.wait_for_function(
                "(sku) => document.querySelector('#summary h2').textContent.startsWith(sku)",
                arg=shots.sku,
            )
            for on in (False, True):
                page.evaluate(_SHOW_ALL_JS, on)
                hits[width, on] = page.evaluate(OVERLAP_JS)
                views[width, on] = dict(page.evaluate(_DEFAULT_VIEW_JS))
        browser.close()
    assert all(v == [] for v in hits.values()), hits
    default = views[shots.width, False]
    assert {k for k, c in default.items() if c == "path"} == {
        "data_revision (2011-W37)", "sales_history", "rolling_4", "sku_age",
        "2011-W36: 82.7", "2011-W37: 160.2",
    }  # fmt: skip
    assert default["christmas_booster"] == "side" and default["OTHER"] == "dim"
    assert "22139 RETROSPOT TEA SET CERAMIC 11 PC" not in default and "lag_52" not in default
    full = views[shots.width, True]
    assert len(full) == 19 and full["lag_52"] == "dim"


_SELECTION_JS = """(id) => {
  const el = state.cy.getElementById(id);
  el.select();
  el.emit("tap");
  const sel = document.getElementById("selection");
  return [sel.querySelector(".plain").textContent, sel.querySelector("details.raw").open,
          sel.querySelector("details.raw").textContent];
}"""


@pytest.mark.browser
def test_viewer_selection_plain_then_raw(chromium: None) -> None:
    """Selected node panel: a plain sentence by default (ratio, cycle, kind, magnitude from the
    JSON, never the raw effect share), raw fields collapsed, with the effect definition."""
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    from forecasttrail.viewer_shots import serve_viewer  # noqa: PLC0415

    shots = get_config().viewer.shots
    doc = json.loads((get_config().paths.viewer_data / "paths.json").read_text(encoding="utf-8"))
    path = next(p for p in doc["paths"] if p["sku"] == shots.sku)
    ev = path["evidence"][0]
    node = next(n["data"] for n in path["elements"]["nodes"] if n["data"]["kind"] == "Change")
    others = [n["data"]["id"] for n in path["elements"]["nodes"]
              if n["data"]["kind"] in ("Forecast", "Driver", "Override", "Planner")]  # fmt: skip
    with serve_viewer(get_config().paths.viewer_data) as url, sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.goto(url)
        page.wait_for_function("() => state.cy && state.cy.nodes().length > 0")
        page.select_option("#sku", shots.sku)
        page.check("#show-all")
        plain, is_open, raw = page.evaluate(_SELECTION_JS, f"Change:{ev['change']}")
        rest = [page.evaluate(_SELECTION_JS, i) for i in others]
        browser.close()
    week = ev["effect_cycle"].split("-")[-1]
    pct = round(node["magnitude"] * 100)
    kind = ev["kind"].replace("_", " ")
    assert plain.startswith(
        f"Effect: {TIMES}{ev['ratio']:.2f} on the {week} forecast (simulated {kind}, +{pct}%)"
    )
    for raw_number in (str(ev["effect"]), f"{ev['effect']:.2f}", f"{round(ev['effect'] * 100)}%"):
        assert raw_number not in plain
    assert not is_open
    assert "effect = (value \u2212 value without the change) \u00f7 value" in raw
    assert str(ev["effect"]) in raw
    for plain_text, open_, raw_text in rest:
        assert plain_text.strip() and not open_ and "id" in raw_text


_STYLES_JS = """() => {
  const m = state.cy.edges("[rel = 'MOVED']");
  const other = state.cy.edges(".path").filter((e) => e.data("rel") !== "MOVED")[0];
  return [{ line: m.style("line-style"), width: parseFloat(m.style("width")) },
          parseFloat(other.style("width")), state.cy.nodes("[kind = 'Planner']")[0].style("label")];
}"""

_STRAIGHT_ACROSS_JS = """() => {
  const m = state.cy.edges("[rel = 'MOVED']");
  const top = state.cy.nodes("[kind = 'Driver']").min((n) => n.position("y")).ele.position();
  m.source().position({ x: top.x - 250, y: top.y - 60 });
  m.style("control-point-distances", [0, 0]);
}"""


@pytest.mark.browser
def test_viewer_legible_and_moved_routed(chromium: None) -> None:
    """Committed viewer JSON at the shots' capture width: every narrated number (x1.37, |FVA|,
    the compared forecasts' labels, the measured-effect label) is at least min_readable_px when
    the frame is scaled to readme_width; the MOVED curve crosses no explanation-path edge, and a
    straight MOVED edge would (the check is live)."""
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    from forecasttrail.viewer_shots import (  # noqa: PLC0415
        MOVED_CROSSES_JS,
        READABLE_JS,
        narrated,
        serve_viewer,
    )

    shots = get_config().viewer.shots
    doc = json.loads((get_config().paths.viewer_data / "paths.json").read_text(encoding="utf-8"))
    path = next(p for p in doc["paths"] if p["sku"] == shots.sku)
    with serve_viewer(get_config().paths.viewer_data) as url, sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": shots.width, "height": shots.height})
        page.goto(url)
        page.wait_for_function("() => state.cy && state.cy.nodes().length > 0")
        page.select_option("#sku", shots.sku)
        page.wait_for_function(
            "(sku) => document.querySelector('#summary h2').textContent.startsWith(sku)",
            arg=shots.sku,
        )
        sizes = page.evaluate(READABLE_JS, [narrated(path, shots), True])
        styles = page.evaluate(_STYLES_JS)
        routed = page.evaluate(MOVED_CROSSES_JS)
        # live check: the change moved above-left of the drivers, edge flattened to a straight
        # line, must cross the lineage path
        page.evaluate(_STRAIGHT_ACROSS_JS)
        page.wait_for_timeout(200)  # control points are recomputed on the next render
        straight = page.evaluate(MOVED_CROSSES_JS)
        browser.close()
    scale = shots.readme_width / shots.width
    assert len(sizes) == len(narrated(path, shots)) + 3, sizes
    assert all(px * scale >= shots.min_readable_px for px in sizes.values()), sizes
    moved, path_width, planner = styles
    assert moved["line"] == "dashed" and moved["width"] < path_width
    assert planner == "Christmas booster (simulated)"  # rendered graph label, not the id
    assert routed == [] and straight and all(not h.endswith("not curved") for h in straight)


@pytest.mark.skipif(not HAS_NODE, reason="node not on PATH")
def test_app_js_why_order_and_reads_marks() -> None:
    """byImpact: |log factor| descending (x0.5 outranks x1.33), base_value, then the remaining
    stored drivers row, last; readsMark keeps the true statements (short text, full wording in
    the title)."""
    js = APP_JS.read_text(encoding="utf-8")
    parts = [
        m.group(0)
        for pat in (r"^const isRemaining = .*?;$", r"^function byImpact\(.*?^\}",
                    r"^const READS = .*?;$", r"^const READS_TITLE = .*?;$",
                    r"^function readsMark\(.*?^\}")
        if (m := re.search(pat, js, re.S | re.M))
    ]  # fmt: skip
    assert len(parts) == 5
    rest = "remaining stored drivers: lag_52, rolling_12 (combined)"
    rows = [{"driver": d, "factor": f} for d, f in
            [(rest, 4.0), ("base_value", 3.0), ("rolling_4", 1.1393), ("price", 0.5),
             ("sku_age", 1.3325)]]  # fmt: skip
    got = _node(parts, f"[byImpact({json.dumps(rows)}).map((r) => r.driver), "
                       "readsMark(true), readsMark(false), readsMark(null)]")  # fmt: skip
    assert got[0] == ["price", "sku_age", "rolling_4", "base_value", rest]
    assert "\u2713 reads changed weeks" in got[1] and 'title="reads the changed weeks"' in got[1]
    assert "\u2717 doesn't" in got[2] and 'title="does not read the changed weeks"' in got[2]
    assert "n/a: model change" in got[3]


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
                "override_cycle": ovr["cycle"], "width": 800, "height": 600, "name": "t",
                "min_readable_px": 1.0}
    )  # fmt: skip
    out = capture(tmp_path / "data", tmp_path / "img", shots)
    assert {k: v.name for k, v in out.items()} == {"a": "t_a.png", "b": "t_b.png", "gif": "t.gif"}
    assert all(v.stat().st_size > 1000 for v in out.values())
