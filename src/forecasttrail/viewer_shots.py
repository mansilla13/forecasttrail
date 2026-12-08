"""WP8 part 2: screenshots + GIF of one explanation path in the static viewer (`make viewer-gif`).

Serves viewer/ with a chosen JSON folder as data/, drives it in headless Chromium (playwright, a
dev dependency: `uv run playwright install chromium-headless-shell`, no sudo) and writes, under
settings [viewer.shots] out_dir:

- <name>_a.png: shot (a), the explained change cycle_from -> cycle_to with the logged change
  selected and its counterfactual effect (MOVED) in the summary;
- <name>_b.png: shot (b), the simulated override of override_cycle selected, labeled with its cycle;
- <name>.gif: the explanation path frame by frame (path, change, MOVED edge, override, planner,
  then the full graph with "Show all drivers and cycles" on).

Each frame carries a one-line caption (templates in [viewer.shots.captions], numbers filled from
the viewer JSON) in a bar injected above the page; it is not part of the viewer UI. The viewport is
`width` x at least `height`, grown so the side panel of every frame fits without scrolling.

Before saving, the page text is checked against the settings and the JSON (SKU, week, cycles,
"this forecast" effect and its ratio, SIMULATED tags) and the node labels of the graph are checked
for overlaps; a problem raises ShotError and writes nothing.

    uv run python -m forecasttrail.viewer_shots [--data DIR] [--out DIR]
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import sys
import tempfile
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from forecasttrail.agent.demo import TIMES
from forecasttrail.config import ROOT, ViewerShotsCfg, get_config
from forecasttrail.fmt import fixed, round_half_away

VIEWER = ROOT / "viewer"


class ShotError(RuntimeError):
    """The page does not show what the configured shots need."""


class _Handler(SimpleHTTPRequestHandler):
    """viewer/ as the site root, `data/*` from a separate folder; no request logging."""

    def __init__(self, *args: Any, viewer: Path, data: Path, **kwargs: Any) -> None:
        self._data = data
        super().__init__(*args, directory=str(viewer), **kwargs)

    def translate_path(self, path: str) -> str:
        clean = path.split("?", 1)[0].split("#", 1)[0]
        if clean.startswith("/data/"):
            name = Path(clean.removeprefix("/data/")).name  # flat folder, no traversal
            return str(self._data / name)
        return super().translate_path(path)

    def log_message(self, format: str, *args: Any) -> None:
        return


@contextlib.contextmanager
def serve_viewer(data_dir: Path, viewer: Path = VIEWER) -> Iterator[str]:
    """Serve the viewer with `data_dir` as data/ on a free localhost port; yields the base URL."""
    handler = functools.partial(_Handler, viewer=viewer, data=data_dir.resolve())
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/index.html"
    finally:
        server.shutdown()
        server.server_close()


@dataclass(frozen=True)
class Frame:
    """One GIF frame: what is selected in the graph (None = nothing)."""

    label: str
    node: str | None = None  # node id
    edge: tuple[str, str] | None = None  # (rel, source node id)
    details: bool = False  # scroll the side panel to the selection's properties
    show_all: bool = False  # "Show all drivers and cycles" on (default: the explanation subgraph)


def _picked(path: dict[str, Any], shots: ViewerShotsCfg) -> tuple[dict[str, Any], dict[str, Any]]:
    """The logged change with a MOVED effect on the displayed forecast, and the override of
    override_cycle, after checking the path is the configured sku/week/cycles."""
    got = (path["week"], path["c1"], path["c2"])
    want = (shots.week, shots.cycle_from, shots.cycle_to)
    if got != want:
        raise ShotError(f"path of {shots.sku} is week/c1/c2 {got}, settings say {want}")
    if "evidence" not in path:
        raise ShotError(
            f"{shots.sku}: viewer JSON has no MOVED evidence (exported before ADR-0023); "
            "re-export it with `make export-json`"
        )
    moved = [e for e in path["evidence"] if e["ratio"] is not None and e["on_displayed_forecast"]]
    if not moved:
        raise ShotError(f"{shots.sku}: no logged change with an effect on the displayed forecast")
    ovr = [o for o in path["overrides"] if o["cycle"] == shots.override_cycle]
    if not ovr:
        raise ShotError(f"{shots.sku}: no override from cycle {shots.override_cycle}")
    return moved[0], ovr[0]


def plan_frames(path: dict[str, Any], shots: ViewerShotsCfg) -> tuple[list[Frame], int, int]:
    """Frames for the configured path, and the indexes of shot (a) and shot (b).

    Checks the JSON first: the path exists for sku/week/cycles, it names a logged change booked in
    cycle_to with a MOVED effect, and it carries an override from override_cycle.
    """
    moved, ovr = _picked(path, shots)
    change = f"Change:{moved['change']}"
    override = f"Override:{ovr['id']}"
    planner = f"Planner:{ovr['planner']}"
    frames = [
        Frame("path"),
        Frame("change", node=change),
        Frame("moved", edge=("MOVED", change), details=True),
        Frame("override", node=override),
        Frame("planner", node=planner, details=True),
        Frame("all", show_all=True),
    ]
    return frames, 1, 3


def ratio_text(ratio: float) -> str:
    """A MOVED effect as the viewer shows it: x1.37."""
    return f"{TIMES}{fixed(ratio, 2)}"


def planner_name(planner_id: str) -> str:
    """Readable planner name, as app.js plainPlanner: christmas_booster -> Christmas booster."""
    words = planner_id.replace("_", " ")
    return words[:1].upper() + words[1:]


def fva_words(fva: float | None, shots: ViewerShotsCfg) -> tuple[str, int]:
    """(verb, units) for the override caption by the sign of the FVA rounded to whole units:
    negative -> fva_verbs.negative ("cost"), positive -> fva_verbs.positive ("added"). A missing
    FVA or one that rounds to 0 has no caption: ShotError."""
    if fva is None:
        raise ShotError("override has no FVA: no caption for shot (b)")
    units = int(round_half_away(fva))
    if units == 0:
        raise ShotError(f"override FVA {fva} rounds to 0 units: no caption for shot (b)")
    return shots.fva_verbs["negative" if units < 0 else "positive"], abs(units)


def captions(path: dict[str, Any], shots: ViewerShotsCfg) -> dict[str, str]:
    """Frame label -> caption, from the [viewer.shots.captions] templates; every number comes from
    the path's JSON (MOVED ratio of the logged change, FVA of the configured override)."""
    moved, ovr = _picked(path, shots)
    verb, units = fva_words(ovr.get("fva"), shots)
    fields = {
        "sku": path["sku"], "description": path.get("description", ""), "week": path["week"],
        "cycle_from": path["c1"], "cycle_to": path["c2"], "override_cycle": ovr["cycle"],
        "planner": ovr["planner"], "planner_name": planner_name(ovr["planner"]),
        "ratio": ratio_text(moved["ratio"]), "fva_verb": verb, "fva_units": units,
    }  # fmt: skip
    frames, _, _ = plan_frames(path, shots)
    missing = sorted({f.label for f in frames} - shots.captions.keys())
    if missing:
        raise ShotError(f"[viewer.shots.captions] lacks {missing}")
    try:
        return {f.label: shots.captions[f.label].format(**fields) for f in frames}
    except KeyError as err:
        raise ShotError(f"[viewer.shots.captions]: unknown field {err}") from err


_SELECT_JS = """([node, rel, source, details]) => {
  const cy = state.cy;
  document.getElementById("details").scrollTop = 0;
  cy.elements().unselect();
  document.getElementById("selection").innerHTML = "";
  let el = null;
  if (node) el = cy.getElementById(node);
  else if (rel) el = cy.edges().filter((e) => e.data("rel") === rel && e.data("source") === source);
  if (!el) return true;
  if (el.length !== 1) return false;
  el.select();
  el.emit("tap");
  if (details) document.getElementById("selection").scrollIntoView();
  return true;
}"""


# Caption bar above the page; `main` is resized so header + caption + main fill the viewport.
_CAPTION_JS = """([text, height]) => {
  let bar = document.getElementById("shot-caption");
  if (!bar) {
    bar = document.createElement("div");
    bar.id = "shot-caption";
    bar.style.cssText = "font:600 17px system-ui,sans-serif;background:#1d2330;color:#fff;" +
      `height:${height}px;line-height:${height}px;padding:0 20px;white-space:nowrap;` +
      "overflow:hidden;text-overflow:ellipsis";  // font first: the shorthand resets line-height
    document.body.prepend(bar);
    const main = document.querySelector("main");
    main.style.height = `calc(100vh - ${main.getBoundingClientRect().top}px)`;
  }
  bar.textContent = text;
}"""

# Viewport height at which the side panel shows its whole content (no scrolling).
_PANEL_JS = """() => {
  const d = document.getElementById("details");
  return Math.ceil(d.getBoundingClientRect().top + d.scrollHeight + 16);
}"""

# Pairs of graph nodes whose boxes (node + label, rendered) intersect.
OVERLAP_JS = """() => {
  const nodes = state.cy.nodes().toArray();
  const boxes = nodes.map((n) => n.renderedBoundingBox({ includeLabels: true }));
  const hits = [];
  for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
    const a = boxes[i], b = boxes[j];
    if (a.x1 < b.x2 && b.x1 < a.x2 && a.y1 < b.y2 && b.y1 < a.y2)
      hits.push([nodes[i].data("name"), nodes[j].data("name")]);
  }
  return hits;
}"""


# Rendered font size (CSS px, before any README scaling) of each narrated number: the smallest
# DOM text holding it, and the graph labels of the compared forecasts and of the MOVED edge.
READABLE_JS = """([texts, graph]) => {
  const out = {};
  const keep = (k, px) => { out[k] = Math.min(out[k] ?? Infinity, px); };
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let t = walk.nextNode(); t; t = walk.nextNode()) {
    const el = t.parentElement;
    if (!el || el.closest("#shot-caption") || !el.getClientRects().length) continue;
    for (const s of texts) if (t.textContent.includes(s))
      keep(s, parseFloat(getComputedStyle(el).fontSize));
  }
  if (graph) {
    const z = state.cy.zoom();
    state.cy.nodes("[?explained]").forEach((n) =>
      keep(n.data("name"), parseFloat(n.style("font-size")) * z));
    state.cy.edges("[rel = 'MOVED']").forEach((e) =>
      keep("MOVED label", parseFloat(e.style("font-size")) * z));
  }
  return out;
}"""

# What the MOVED curve runs into (sampled quadratic pieces): explanation-path and ADJUSTS edges it
# crosses (straight segments), and node + label boxes other than its own ends it enters.
MOVED_CROSSES_JS = """() => {
  const cross = (a, b, c, d) => {
    const o = (p, q, r) => Math.sign((q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x));
    return o(a, b, c) * o(a, b, d) < 0 && o(c, d, a) * o(c, d, b) < 0;
  };
  const hits = [];
  state.cy.edges("[rel = 'MOVED']").forEach((m) => {
    // cytoscape draws an unbundled bezier as quadratic pieces: control point c[i], ends at the
    // midpoints between control points (the first starts at the source, the last ends at target)
    const c = m.controlPoints() || [];
    if (!c.length) { hits.push(`${m.id()}: not curved`); return; }
    const mid = (a, b) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
    const pts = [];
    c.forEach((cp, i) => {
      const a = i ? mid(c[i - 1], cp) : m.sourceEndpoint();
      const b = i < c.length - 1 ? mid(cp, c[i + 1]) : m.targetEndpoint();
      for (let k = 0; k <= 40; k++) {
        const u = k / 40;
        pts.push({ x: (1 - u) ** 2 * a.x + 2 * u * (1 - u) * cp.x + u * u * b.x,
                   y: (1 - u) ** 2 * a.y + 2 * u * (1 - u) * cp.y + u * u * b.y });
      }
    });
    state.cy.edges(".path, [rel = 'ADJUSTS']").forEach((e) => {
      if (e.same(m)) return;
      const a = e.sourceEndpoint(), b = e.targetEndpoint();
      for (let i = 1; i < pts.length; i++) if (cross(pts[i - 1], pts[i], a, b)) {
        hits.push(e.id()); return;
      }
    });
    state.cy.nodes().forEach((n) => {
      if (n.same(m.source()) || n.same(m.target())) return;
      const bb = n.boundingBox({ includeLabels: true });
      if (pts.some((p) => p.x > bb.x1 && p.x < bb.x2 && p.y > bb.y1 && p.y < bb.y2))
        hits.push(`label:${n.data("name")}`);
    });
  });
  return hits;
}"""


def narrated(path: dict[str, Any], shots: ViewerShotsCfg) -> list[str]:
    """The numbers the video narrates, as the viewer shows them: MOVED ratio, |FVA|."""
    moved, ovr = _picked(path, shots)
    return [ratio_text(moved["ratio"]), f"{fixed(abs(ovr['fva']), 1)} units"]


def page_checks(summary: str, path: dict[str, Any], shots: ViewerShotsCfg) -> list[str]:
    """Problems with the rendered summary text (empty = shot (a) and (b) content is on screen)."""
    moved, ovr = _picked(path, shots)
    ovr_week = shots.override_cycle.split("-")[-1]
    need = [
        f"Target week {shots.week}",
        f"between cycles {shots.cycle_from} and",
        shots.cycle_to,
        f"moved this forecast {ratio_text(moved['ratio'])}",
        "SIMULATED",
        "Why it changed",
        f"{ovr_week} forecast (other cycle)",
        f"{fixed(abs(ovr['fva']), 1)} units: override",
        planner_name(ovr["planner"]) + (" (simulated)" if ovr.get("simulated") else ""),
    ]
    need += [o["label"] for o in path["overrides"] if o["cycle"] == shots.override_cycle]
    return [f"summary lacks {s!r}" for s in need if s not in summary]


_SIMULATED_FRAMES = ("change", "override", "planner")

# Set the viewer's "Show all drivers and cycles" toggle (redraws only when it changes).
_SHOW_ALL_JS = """(on) => {
  const box = document.getElementById("show-all");
  if (box.checked !== on) { box.checked = on; box.dispatchEvent(new Event("change")); }
}"""


def _select(page: Any, f: Frame) -> None:
    page.evaluate(_SHOW_ALL_JS, f.show_all)
    args = [f.node, *(f.edge or (None, None)), f.details]
    if not page.evaluate(_SELECT_JS, args):
        raise ShotError(f"frame {f.label}: element not found once in the graph")


def _shoot(
    page: Any, url: str, path: dict[str, Any], shots: ViewerShotsCfg, tmp: Path
) -> list[Path]:
    """Load the viewer, check it, size the viewport to the side panel, screenshot every frame."""
    frames, _, _ = plan_frames(path, shots)
    texts = captions(path, shots)
    page.goto(url)
    page.wait_for_function("() => state.cy && state.cy.nodes().length > 0")
    page.select_option("#sku", shots.sku)
    page.wait_for_function(
        "(sku) => document.querySelector('#summary h2')?.textContent.startsWith(sku)",
        arg=shots.sku,
    )
    if page.is_visible("#error"):
        raise ShotError(f"viewer error: {page.inner_text('#error')}")
    problems = page_checks(page.inner_text("#summary"), path, shots)
    if problems:
        raise ShotError("; ".join(problems))
    page.evaluate(_CAPTION_JS, [texts[frames[0].label], shots.caption_height])
    # One frame size for the GIF: tall enough for the longest side panel of any frame.
    need = shots.height
    for f in frames:
        _select(page, f)
        need = max(need, page.evaluate(_PANEL_JS))
    page.set_viewport_size({"width": shots.width, "height": need})
    page.evaluate("(sku) => showPath(sku)", shots.sku)  # redraw + refit at the final size
    for on in (True, False):  # both views, ending on the default one
        page.evaluate(_SHOW_ALL_JS, on)
        overlaps = page.evaluate(OVERLAP_JS)
        if overlaps:
            raise ShotError(f"overlapping node labels (show all: {on}): {overlaps}")
        crosses = page.evaluate(MOVED_CROSSES_JS)
        if crosses:
            raise ShotError(f"measured-effect edge runs into {crosses} (show all: {on})")
    pngs: list[Path] = []
    scale = shots.readme_width / shots.width
    legible: dict[str, float] = {}
    for i, f in enumerate(frames):
        _select(page, f)
        page.evaluate(_CAPTION_JS, [texts[f.label], shots.caption_height])
        if f.label in _SIMULATED_FRAMES and "SIMULATED" not in page.inner_text("#selection"):
            raise ShotError(f"frame {f.label}: selection not labeled SIMULATED")
        page.wait_for_timeout(shots.redraw_wait_ms)
        # graph labels shrink in the full view by design; its side panel is still checked
        sizes = page.evaluate(READABLE_JS, [narrated(path, shots), not f.show_all])
        for k, px in sizes.items():
            legible[k] = min(legible.get(k, px * scale), px * scale)
        png = tmp / f"{i:02d}_{f.label}.png"
        page.screenshot(path=str(png))
        pngs.append(png)
    small = {k: round(v, 1) for k, v in legible.items() if v < shots.min_readable_px}
    if small or len(legible) < len(narrated(path, shots)) + 3:
        raise ShotError(f"not legible at {shots.readme_width} px (min {shots.min_readable_px}): "
                        f"{small or legible}")  # fmt: skip
    print(
        f"font px at {shots.readme_width} px wide: "
        + ", ".join(f"{k} {v:.1f}" for k, v in sorted(legible.items()))
    )
    return pngs


def capture(data_dir: Path, out_dir: Path, shots: ViewerShotsCfg | None = None) -> dict[str, Path]:
    """Drive the viewer on `data_dir`, check the page, write shot (a), shot (b) and the GIF."""
    from PIL import Image  # noqa: PLC0415
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    shots = shots or get_config().viewer.shots
    doc = json.loads((data_dir / "paths.json").read_text(encoding="utf-8"))
    path = next((p for p in doc["paths"] if p["sku"] == shots.sku), None)
    if path is None:
        raise ShotError(f"SKU {shots.sku} is not in {data_dir / 'paths.json'}")
    _, shot_a, shot_b = plan_frames(path, shots)

    with tempfile.TemporaryDirectory() as tmp, serve_viewer(data_dir) as url:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": shots.width, "height": shots.height})
            try:
                pngs = _shoot(page, url, path, shots, Path(tmp))
            finally:
                browser.close()

        out_dir.mkdir(parents=True, exist_ok=True)
        out = {
            "a": out_dir / f"{shots.name}_a.png",
            "b": out_dir / f"{shots.name}_b.png",
            "gif": out_dir / f"{shots.name}.gif",
        }
        out["a"].write_bytes(pngs[shot_a].read_bytes())
        out["b"].write_bytes(pngs[shot_b].read_bytes())
        images = [Image.open(p).convert("RGB").quantize(colors=shots.gif_colors) for p in pngs]
        images[0].save(
            out["gif"],
            save_all=True,
            append_images=images[1:],
            duration=shots.frame_delay_ms,
            loop=0,
            optimize=True,
        )
    return out


def main(argv: list[str] | None = None) -> int:
    cfg = get_config()
    parser = argparse.ArgumentParser(description="Viewer shots (a), (b) and GIF of [viewer.shots].")
    parser.add_argument("--data", type=Path, default=cfg.paths.viewer_data, help="viewer JSON dir")
    parser.add_argument("--out", type=Path, default=ROOT / cfg.viewer.shots.out_dir)
    args = parser.parse_args(argv)
    try:
        out = capture(args.data, args.out, cfg.viewer.shots)
    except ShotError as err:
        print(f"viewer-gif: {err}", file=sys.stderr)
        return 1
    for path in out.values():
        print(f"{path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}: "
              f"{path.stat().st_size / 1024:.0f} KB")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
