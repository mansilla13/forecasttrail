"""WP9: render the technical report (Markdown) to PDF (`make report-pdf`).

markdown-it-py (already a Rich dependency) turns the Markdown into HTML with a small print
stylesheet; playwright's headless Chromium (dev dependency, `make browser`) prints it with
`page.pdf()`. No other dependency.

    uv run python -m forecasttrail.report_pdf [--src docs/technical-report.md]
                                              [--out docs/forecasttrail-technical-report.pdf]
"""

from __future__ import annotations

import argparse
import html
import re
from pathlib import Path

from markdown_it import MarkdownIt
from playwright.sync_api import sync_playwright

from forecasttrail.config import ROOT

SRC = ROOT / "docs" / "technical-report.md"
OUT = ROOT / "docs" / "forecasttrail-technical-report.pdf"

CSS = """
@page { size: A4; margin: 16mm 14mm; }
body { font-family: "DejaVu Serif", Georgia, serif; font-size: 9.5pt; line-height: 1.35;
       color: #111; }
h1 { font-size: 16pt; margin: 0 0 6pt; }
h2 { font-size: 11.5pt; margin: 10pt 0 3pt; border-bottom: 0.5pt solid #999; }
p, li { margin: 3pt 0; }
ul { padding-left: 14pt; margin: 3pt 0; }
code { font-family: "DejaVu Sans Mono", monospace; font-size: 8pt; }
table { border-collapse: collapse; margin: 4pt 0 6pt; font-size: 6.6pt;
        font-family: "DejaVu Sans", sans-serif; page-break-inside: avoid; }
th, td { border: 0.4pt solid #bbb; padding: 1.5pt 3pt; text-align: left; }
th { background: #eee; }
a { color: #1a4f8b; text-decoration: none; }
"""


def to_html(markdown: str) -> str:
    """Markdown -> a standalone HTML page with the print stylesheet (pure)."""
    body = MarkdownIt("commonmark").enable("table").render(markdown)
    m = re.search(r"^# (.+)$", markdown, re.M)
    title = html.escape(m.group(1) if m else "Report")
    return (
        f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{title}</title>'
        f"<style>{CSS}</style></head><body>{body}</body></html>"
    )


def page_count(pdf: bytes) -> int:
    """Pages in a PDF written by Chromium (one `/Type /Page` object per page)."""
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", pdf))


def render(src: Path = SRC, out: Path = OUT) -> int:
    """Render `src` to the PDF `out`; returns the page count."""
    page_html = to_html(src.read_text(encoding="utf-8"))
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content(page_html, wait_until="load")
            pdf = page.pdf(format="A4", print_background=True, prefer_css_page_size=True)
        finally:
            browser.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(pdf)
    return page_count(pdf)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("--src", type=Path, default=SRC)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    pages = render(args.src, args.out)
    print(f"{args.out} ({pages} pages)")


if __name__ == "__main__":
    main()
