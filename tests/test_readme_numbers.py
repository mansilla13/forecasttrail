"""WP9 proving test: every number in the README's tour and Results section appears in
eval/report.md (README numbers come only from `make eval`, never typed by hand)."""

from __future__ import annotations

import re
import subprocess
import sys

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
BADGE_TESTS = re.compile(r"!\[tests: (\d+)\+\]\(https://img\.shields\.io/badge/tests-(\d+)%2B-")


def _badge(pattern: re.Pattern[str]) -> int:
    m = pattern.search((ROOT / "README.md").read_text(encoding="utf-8"))
    assert m and m.group(1) == m.group(2), "badge missing or alt text and image disagree"
    return int(m.group(1))


def test_readme_adr_badge_counts_the_adrs() -> None:
    assert _badge(BADGE_ADRS) == len(list((ROOT / "docs" / "adr").glob("0*.md")))


def test_readme_test_badge_is_a_floor_of_the_collected_tests() -> None:
    """`pytest --collect-only -q` (subprocess, ~2 s) collects at least the badge's floor."""
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    ).stdout
    m = re.search(r"^(\d+) tests? collected", out, re.M)
    assert m, out[-500:]
    assert int(m.group(1)) >= _badge(BADGE_TESTS)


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
    assert readme.splitlines()[2].startswith("**Auditable forecasting")
