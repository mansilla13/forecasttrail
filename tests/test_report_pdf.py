"""WP9: the technical report renders to PDF (`make report-pdf`, forecasttrail.report_pdf)."""

from __future__ import annotations

from pathlib import Path

import pytest

from forecasttrail.config import ROOT
from forecasttrail.report_pdf import OUT, SRC, page_count, render, to_html

TITLE = "ForecastTrail: Auditable Forecasting with a Provenance Graph"


def test_report_html_has_title_and_tables() -> None:
    page = to_html(SRC.read_text(encoding="utf-8"))
    assert f"<title>{TITLE}</title>" in page
    assert page.count("<table>") >= 8


def test_committed_pdf_is_two_to_four_pages() -> None:
    assert OUT == ROOT / "docs" / "forecasttrail-technical-report.pdf"
    pdf = OUT.read_bytes()
    assert pdf.startswith(b"%PDF")
    assert 2 <= page_count(pdf) <= 4


@pytest.mark.browser
def test_report_pdf_renders(tmp_path: Path) -> None:
    out = tmp_path / "report.pdf"
    pages = render(SRC, out)
    assert out.read_bytes().startswith(b"%PDF")
    assert 2 <= pages <= 4
