"""WP9: every number in the video script and the Devpost text comes from eval/report.md or from
the committed viewer JSON (effect ratios to 2 decimals, FVA to 1 decimal), never typed by hand."""

from __future__ import annotations

import json
import re

import pytest

from forecasttrail.config import ROOT

NUMBER = re.compile(r"(?<![\w.])-?\d+\.\d+(?![\w.])")
WITH_CI = re.compile(r"-?\d+\.\d+ \[-?\d+\.\d+, -?\d+\.\d+\]")
MINUS = chr(0x2212)  # typographic minus in prose
DOCS = ["docs/video-script.md", "docs/devpost.md"]


def viewer_numbers() -> set[str]:
    """Numbers the viewer shows for the committed paths: ratios (x1.37), |FVA| (15.1)."""
    paths = json.loads((ROOT / "viewer" / "data" / "paths.json").read_text(encoding="utf-8"))
    out: set[str] = set()
    for p in paths["paths"]:
        for e in p.get("evidence") or []:
            if e.get("ratio") is not None:
                out.add(f"{e['ratio']:.2f}")
        for o in p.get("overrides") or []:
            if o.get("fva") is not None:
                out |= {f"{o['fva']:.1f}", f"{abs(o['fva']):.1f}"}
    return out


@pytest.mark.parametrize("doc", DOCS)
def test_submission_numbers_have_a_source(doc: str) -> None:
    text = (ROOT / doc).read_text(encoding="utf-8").replace(MINUS, "-")
    report = (ROOT / "eval" / "report.md").read_text(encoding="utf-8")
    allowed = viewer_numbers()
    numbers = NUMBER.findall(text)
    assert numbers, doc
    missing = sorted(
        {n for n in numbers if n not in report and n.lstrip("-") not in report and n not in allowed}
    )
    assert not missing, f"{doc}: numbers with no source: {missing}"
    bad = [t for t in WITH_CI.findall(text) if t not in report]
    assert not bad, f"{doc}: estimate+CI not verbatim in eval/report.md: {bad}"


def test_viewer_numbers_include_the_demo_path() -> None:
    nums = viewer_numbers()
    assert "1.37" in nums and "15.1" in nums
