"""WP9: every number in the video script, the Devpost text and the technical report comes from
eval/report.md or from the committed viewer JSON (effect ratios to 2 decimals, FVA to 1 decimal),
never typed by hand.

Spoken roundings ("15 units", "48 tries", "96.5 percent", "82.7") are allowed only through the explicit
mapping in `rounded_sources`, each derived from its source; any other number still fails."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from forecasttrail.config import ROOT

NUMBER = re.compile(r"(?<![\w.])-?\d+\.\d+(?![\w.])")
WITH_CI = re.compile(r"-?\d+\.\d+ \[-?\d+\.\d+, -?\d+\.\d+\]")
SPOKEN = re.compile(r"(?<![\w.])\d+ (?:percent|units|tries)\b")
DECIMAL_SPOKEN = re.compile(r"(?<![\w.])\d+\.\d+ percent\b")
MINUS = chr(0x2212)  # typographic minus in prose
DOCS = ["docs/video-script.md", "docs/devpost.md", "docs/technical-report.md"]
# quoted third-party sentences (with their own percentages) are not our numbers
EXCLUDED_LINE_PREFIXES = ("Gartner predicts",)
NOT_NUMBERS = ("CC BY 4.0",)  # license names
DEMO_SKU, DEMO_C1, DEMO_C2, DEMO_WEEK = "22139", "2011-W36", "2011-W37", "2011-W40"


def _report() -> str:
    return (ROOT / "eval" / "report.md").read_text(encoding="utf-8")


def _paths() -> list[dict[str, Any]]:
    data = json.loads((ROOT / "viewer" / "data" / "paths.json").read_text(encoding="utf-8"))
    return data["paths"]


def _doc_text(doc: str) -> str:
    text = (ROOT / doc).read_text(encoding="utf-8").replace(MINUS, "-")
    for name in NOT_NUMBERS:
        text = text.replace(name, "")
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith(EXCLUDED_LINE_PREFIXES)]
    return "\n".join(lines)


def viewer_numbers() -> set[str]:
    """Numbers the viewer shows for the committed paths: ratios (x1.37), |FVA| (15.1)."""
    out: set[str] = set()
    for p in _paths():
        for e in p.get("evidence") or []:
            if e.get("ratio") is not None:
                out.add(f"{e['ratio']:.2f}")
        for o in p.get("overrides") or []:
            if o.get("fva") is not None:
                out |= {f"{o['fva']:.1f}", f"{abs(o['fva']):.1f}"}
    return out


def rounded_sources() -> dict[str, str]:
    """Explicit mapping: rounded number allowed in the docs -> its source (derived, not typed)."""
    demo = next(p for p in _paths() if (p["sku"], p["c1"], p["c2"]) == (DEMO_SKU, DEMO_C1, DEMO_C2))
    moved = next(e for e in demo["evidence"] if e["kind"] == "data_revision")
    override = next(o for o in demo["overrides"] if o["planner"] == "christmas_booster")
    forecasts = {
        n["data"]["cycle"]: n["data"]["value"]
        for n in demo["elements"]["nodes"]
        if n["data"].get("kind") == "Forecast" and n["data"].get("target_week") == DEMO_WEEK
    }
    booster = re.search(r"^\| planner \| christmas_booster \| (\d+) \|", _report(), re.M)
    assert booster, "christmas_booster FVA row missing from eval/report.md"
    found = re.search(
        r"^\| data_revision \| \\\|effect\\\| > 0\.05 \| \d+ \| \d+ \| (\d\.\d+) ",
        _report(),
        re.M,
    )
    assert found, "E3a data_revision |effect| > 0.05 row missing from eval/report.md"
    hit = float(found.group(1)) * 100
    price = re.search(
        r"^\| price_change \| \\\|effect\\\| > 0\.05 \| \d+ \| \d+ \| (\d\.\d+) ",
        _report(),
        re.M,
    )
    assert price, "E3a price_change |effect| > 0.05 row missing from eval/report.md"
    return {
        f"{moved['ratio']:.2f}": f"{DEMO_SKU} MOVED ratio (times / x), viewer JSON",
        f"{round(abs(override['fva']))} units": f"{DEMO_SKU} christmas override |FVA|, viewer JSON",
        f"{booster.group(1)} tries": "christmas_booster n, FVA table, report",
        f"{hit:.1f}": "E3a data_revision |effect| > 0.05 top-1 x 100, report",
        f"{round(hit, 1):.1f} percent": "the same top-1 x 100, spoken",
        f"{round(float(price.group(1)) * 100)}%": "E3a price_change |effect| > 0.05 top-1, report",
        f"{forecasts[DEMO_C1]:.1f}": f"{DEMO_SKU} {DEMO_WEEK} forecast, cycle {DEMO_C1}",
        f"{forecasts[DEMO_C2]:.1f}": f"{DEMO_SKU} {DEMO_WEEK} forecast, cycle {DEMO_C2}",
    }


def unsourced(text: str) -> list[str]:
    """Numbers in `text` with no source: decimals must be a number token of eval/report.md, a
    viewer number or a mapped rounding; spoken integers ("N percent", "N units") must be mapped."""
    report_tokens = set(NUMBER.findall(_report().replace(MINUS, "-")))
    allowed = report_tokens | viewer_numbers() | set(rounded_sources())
    bad = {n for n in NUMBER.findall(text) if n not in allowed and n.lstrip("-") not in allowed}
    bad |= {s for s in SPOKEN.findall(text) if s not in rounded_sources()}
    bad |= {s for s in DECIMAL_SPOKEN.findall(text) if s not in rounded_sources()}
    return sorted(bad)


@pytest.mark.parametrize("doc", DOCS)
def test_submission_numbers_have_a_source(doc: str) -> None:
    text = _doc_text(doc)
    assert NUMBER.findall(text), doc
    missing = unsourced(text)
    assert not missing, f"{doc}: numbers with no source: {missing}"
    bad = [t for t in WITH_CI.findall(text) if t not in _report()]
    assert not bad, f"{doc}: estimate+CI not verbatim in eval/report.md: {bad}"


def test_rounding_map_is_the_expected_one() -> None:
    assert set(rounded_sources()) == {
        "1.37",
        "15 units",
        "48 tries",
        "96.5",
        "96.5 percent",
        "42%",
        "82.7",
        "160.2",
    }


def test_unknown_numbers_still_fail() -> None:
    assert unsourced("cost 16 units, 38 percent, 82.8 and 0.88, 47 tries, 96.4 percent") == [
        "0.88",
        "16 units",
        "38 percent",
        "47 tries",
        "82.8",
        "96.4",
        "96.4 percent",
    ]
    ok = "cost 15 units, 48 tries, 96.5 percent, 96.5%, 82.7, 160.2, x1.37, times 1.37, 0.965"
    assert unsourced(ok) == []


def test_under_a_minute_matches_the_measured_first_result() -> None:
    """The video's "under a minute" stands on the README badge's measured clean-clone time."""
    video = (ROOT / "docs" / "video-script.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    m = re.search(r"badge/first%20result-(\d+)%20s-", readme)
    assert m, "first-result badge missing from README"
    assert "under a minute" in video
    assert int(m.group(1)) < 60


def test_viewer_numbers_include_the_demo_path() -> None:
    nums = viewer_numbers()
    assert "1.37" in nums and "15.1" in nums


def test_gartner_sentence_is_excluded_only_as_a_whole_line() -> None:
    devpost = (ROOT / "docs" / "devpost.md").read_text(encoding="utf-8")
    assert any(ln.startswith("Gartner predicts") for ln in devpost.splitlines())
    assert "Gartner predicts" not in _doc_text("docs/devpost.md")


def test_technical_report_tables_are_quoted_verbatim() -> None:
    """Every table line of the technical report is a line of eval/report.md."""
    report_lines = set(_report().splitlines())
    tr = (ROOT / "docs" / "technical-report.md").read_text(encoding="utf-8")
    rows = [ln for ln in tr.splitlines() if ln.startswith("|")]
    assert len(rows) >= 30
    missing = [r for r in rows if r not in report_lines]
    assert not missing, f"technical report table rows not verbatim in eval/report.md: {missing}"


def test_video_price_change_share_is_the_mapped_one() -> None:
    """Whole-number shares on the video's rigor card ("N%") must be mapped (here 42%)."""
    video = _doc_text("docs/video-script.md")
    shown = re.findall(r"Price changes: (\d+%)", video)
    if not shown:  # the on-screen column was removed from the script
        return
    assert set(shown) <= set(rounded_sources())
