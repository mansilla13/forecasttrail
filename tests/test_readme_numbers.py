"""WP9 proving test: every number in the README's tour and Results section appears in
eval/report.md (README numbers come only from `make eval`, never typed by hand)."""

from __future__ import annotations

import re

from forecasttrail.config import ROOT

NUMBER = re.compile(r"(?<![\w.])-?\d+\.\d+(?![\w.])")
# an estimate with its CI, e.g. "0.965 [0.912, 1.000]": must appear verbatim in the report, so a
# typo cannot hide behind the same number appearing elsewhere
WITH_CI = re.compile(r"-?\d+\.\d+ \[-?\d+\.\d+, -?\d+\.\d+\]")


def _section(text: str, start: str, end: str) -> str:
    i = text.index(start)
    return text[i : text.index(end, i + len(start))]


def readme_claims() -> str:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    tour = _section(readme, "**30-second tour.**", "\n\n")
    return tour + "\n" + _section(readme, "## Results", "\n## ")


def readme_numbers() -> list[str]:
    return NUMBER.findall(readme_claims())


def test_readme_numbers_come_from_the_report() -> None:
    report = (ROOT / "eval" / "report.md").read_text(encoding="utf-8")
    numbers = readme_numbers()
    assert len(numbers) >= 30  # the section was found and parsed
    missing = sorted({n for n in numbers if n not in report and n.lstrip("-") not in report})
    assert not missing, f"README numbers not in eval/report.md: {missing}"


def test_number_pattern_skips_versions_and_ids() -> None:
    assert NUMBER.findall("Cytoscape 3.30.2, qwen3.5, ADR-0022, WAPE 0.650 [-0.048, 1.000]") == [
        "0.650",
        "-0.048",
        "1.000",
    ]


def test_readme_estimates_with_ci_match_the_report_verbatim() -> None:
    report = (ROOT / "eval" / "report.md").read_text(encoding="utf-8")
    triples = WITH_CI.findall(readme_claims())
    assert len(triples) >= 10
    missing = [t for t in triples if t not in report]
    assert not missing, f"README estimate+CI not verbatim in eval/report.md: {missing}"
