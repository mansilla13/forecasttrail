"""WP9: the README test badge is a floor of the tests that PASSED in CI (not the collected count).

CI writes pytest's JUnit XML (`--junitxml=test-results.xml`); this check reads it and fails when
passed = tests - failures - errors - skipped is below the README badge
`![tests passing: N+](https://img.shields.io/badge/tests%20passing-N%2B-brightgreen)`.
The README is the only place the floor is written.

    uv run python -m forecasttrail.check_test_badge [test-results.xml] [--readme README.md]
"""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from forecasttrail.config import ROOT

BADGE = re.compile(
    r"!\[tests passing: (\d+)\+\]"
    r"\(https://img\.shields\.io/badge/tests%20passing-(\d+)%2B-brightgreen\)"
)
COUNTS = ("tests", "failures", "errors", "skipped")


def badge_floor(readme: str) -> int:
    """N of the README's "tests passing: N+" badge (alt text and image must agree)."""
    m = BADGE.search(readme)
    if not m:
        raise ValueError("README has no 'tests passing: N+' badge")
    if m.group(1) != m.group(2):
        raise ValueError(f"badge alt text ({m.group(1)}) and image ({m.group(2)}) disagree")
    return int(m.group(1))


def passed_count(junit_xml: str) -> int:
    """Passed tests in a JUnit XML report: sum over <testsuite> of tests - failures - errors -
    skipped (the root may be <testsuites> or a single <testsuite>)."""
    root = ET.fromstring(junit_xml)  # our own pytest output, not untrusted input
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    if not suites:
        raise ValueError("no <testsuite> in the JUnit XML")
    total = {k: sum(int(s.get(k, "0")) for s in suites) for k in COUNTS}
    return total["tests"] - total["failures"] - total["errors"] - total["skipped"]


def check(junit_xml: str, readme: str) -> tuple[bool, str]:
    passed, floor = passed_count(junit_xml), badge_floor(readme)
    ok = passed >= floor
    verdict = "ok" if ok else "below the README badge floor; lower N or fix the tests"
    return ok, f"tests passed: {passed}; README badge floor: {floor}+ ({verdict})"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="README test badge <= passed tests")
    ap.add_argument("junit", nargs="?", type=Path, default=ROOT / "test-results.xml")
    ap.add_argument("--readme", type=Path, default=ROOT / "README.md")
    args = ap.parse_args(argv)
    ok, msg = check(args.junit.read_text(encoding="utf-8"), args.readme.read_text(encoding="utf-8"))
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
