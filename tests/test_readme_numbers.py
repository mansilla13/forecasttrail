"""WP9 proving test: every number in the README's tour and Results section appears in
eval/report.md (README numbers come only from `make eval`, never typed by hand)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from forecasttrail.check_test_badge import badge_floor, check, main, passed_count
from forecasttrail.config import ROOT

BADGE_MD = "![tests passing: {n}+](https://img.shields.io/badge/tests%20passing-{m}%2B-brightgreen)"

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
    tokens = set(NUMBER.findall(report.replace(chr(0x2212), "-")))
    missing = sorted({n for n in numbers if n not in tokens and n.lstrip("-") not in tokens})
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


BADGE_ADRS = re.compile(r"!\[ADRs: (\d+)\]\(https://img\.shields\.io/badge/ADRs-(\d+)-")


def _badge(pattern: re.Pattern[str]) -> int:
    m = pattern.search((ROOT / "README.md").read_text(encoding="utf-8"))
    assert m and m.group(1) == m.group(2), "badge missing or alt text and image disagree"
    return int(m.group(1))


def test_readme_adr_badge_counts_the_adrs() -> None:
    assert _badge(BADGE_ADRS) == len(list((ROOT / "docs" / "adr").glob("0*.md")))


def _junit(tests: int, failures: int = 0, errors: int = 0, skipped: int = 0) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest" '
        f'errors="{errors}" failures="{failures}" skipped="{skipped}" tests="{tests}" '
        'time="1.0"></testsuite></testsuites>'
    )


def test_test_badge_is_parsed_from_the_readme() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert badge_floor(readme) > 0
    assert badge_floor(BADGE_MD.format(n=575, m=575)) == 575
    with pytest.raises(ValueError, match="disagree"):
        badge_floor(BADGE_MD.format(n=575, m=580))
    with pytest.raises(ValueError, match="no 'tests passing"):
        badge_floor("![tests: 650+](https://img.shields.io/badge/tests-650%2B-brightgreen)")


def test_passed_count_excludes_failures_errors_and_skips() -> None:
    assert passed_count(_junit(700, failures=2, errors=1, skipped=90)) == 607
    single = '<testsuite tests="3" failures="0" errors="0" skipped="1"></testsuite>'
    assert passed_count(single) == 2


def test_badge_check_passes_above_and_fails_below_the_floor(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(BADGE_MD.format(n=575, m=575), encoding="utf-8")
    above, below = tmp_path / "above.xml", tmp_path / "below.xml"
    above.write_text(_junit(700, failures=0, skipped=120), encoding="utf-8")  # 580 passed
    below.write_text(_junit(700, failures=10, skipped=120), encoding="utf-8")  # 570 passed
    assert check(above.read_text(), readme.read_text())[0]
    assert check(_junit(575), readme.read_text())[0]  # equal to the floor passes
    assert main([str(above), "--readme", str(readme)]) == 0
    assert main([str(below), "--readme", str(readme)]) == 1


def test_readme_badges_and_report_links_are_at_the_top() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    top = readme[: readme.index("## Use case")]
    for needle in (
        "actions/workflows/ci.yml/badge.svg",
        "46 s to first result",
        "no API key",
        "docs/forecasttrail-technical-report.pdf",
        "docs/technical-report.md",
    ):
        assert needle in top, needle
    results = _section(readme, "## Results", "\n## ")
    assert "docs/forecasttrail-technical-report.pdf" in results
    assert "docs/technical-report.md" in results
    lines = readme.splitlines()
    assert lines[0] == "<picture>" and "docs/img/brand/logo-light.svg" in readme[:400]
    h1 = lines.index("# ForecastTrail")
    assert lines[h1 + 2].startswith("**Auditable forecasting")
