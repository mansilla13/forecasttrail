"""The viewer is a self-contained static site (GitHub Pages serves viewer/ as is): no external
URLs in its own HTML, JS or CSS, data loaded by relative paths, Cytoscape vendored."""

from __future__ import annotations

import re

from forecasttrail.config import ROOT

VIEWER = ROOT / "viewer"
URL = re.compile(r"(?:https?:)?//[a-z0-9.-]+\.[a-z]{2,}", re.IGNORECASE)


def test_viewer_makes_no_external_requests() -> None:
    own = [p for p in VIEWER.iterdir() if p.suffix in {".html", ".js", ".css"}]
    assert own, "viewer files not found"
    hits = {p.name: URL.findall(p.read_text(encoding="utf-8")) for p in own}
    assert not any(hits.values()), hits


def test_viewer_loads_vendored_cytoscape_and_relative_data() -> None:
    html = (VIEWER / "index.html").read_text(encoding="utf-8")
    assert 'src="vendor/cytoscape.min.js"' in html
    assert (VIEWER / "vendor" / "cytoscape.min.js").is_file()
    assert "fetch(`data/" in (VIEWER / "app.js").read_text(encoding="utf-8")


def test_pages_workflow_serves_only_the_viewer_and_runs_manually() -> None:
    wf = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    assert "path: viewer" in wf and "workflow_dispatch" in wf and "push:" not in wf


def test_favicon_is_served_from_the_viewer_folder() -> None:
    html = (VIEWER / "index.html").read_text(encoding="utf-8")
    assert '<link rel="icon" href="favicon.svg" type="image/svg+xml">' in html
    svg = (VIEWER / "favicon.svg").read_text(encoding="utf-8")
    assert "<script" not in svg.lower() and "href=" not in svg
    brand = VIEWER.parent / "docs" / "img" / "brand" / "icon.svg"
    assert (VIEWER / "favicon.svg").read_bytes() == brand.read_bytes()


def test_brand_images_referenced_by_the_readme_exist() -> None:
    readme = (VIEWER.parent / "README.md").read_text(encoding="utf-8")
    for path in ("docs/img/brand/logo-light.svg", "docs/img/brand/logo-dark.svg"):
        assert path in readme
        assert (VIEWER.parent / path).is_file()
