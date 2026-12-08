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
