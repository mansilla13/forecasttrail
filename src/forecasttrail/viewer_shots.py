"""WP8 part 2: screenshots + GIF of one explanation path in the static viewer (`make viewer-gif`).

Serves viewer/ with a chosen JSON folder as data/, drives it in headless Chromium (playwright, a
dev dependency: `uv run playwright install chromium-headless-shell`, no sudo) and writes, under
settings [viewer.shots] out_dir:

- <name>_a.png: shot (a), the explained change cycle_from -> cycle_to with the logged change
  selected and its counterfactual effect (MOVED) in the summary;
- <name>_b.png: shot (b), the simulated override of override_cycle selected, labeled with its cycle;
- <name>.gif: the explanation path frame by frame (path, change, MOVED edge, override, planner),
  with the side panel scrolled to the selected element's properties where useful.

Before saving, the page text is checked against the settings (SKU, week, cycles, "this forecast"
effect label, SIMULATED tags); a mismatch raises ShotError and writes nothing.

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


def plan_frames(path: dict[str, Any], shots: ViewerShotsCfg) -> tuple[list[Frame], int, int]:
    """Frames for the configured path, and the indexes of shot (a) and shot (b).

    Checks the JSON first: the path exists for sku/week/cycles, it names a logged change booked in
    cycle_to with a MOVED effect, and it carries an override from override_cycle.
    """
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
    change = f"Change:{moved[0]['change']}"
    ovr = [o for o in path["overrides"] if o["cycle"] == shots.override_cycle]
    if not ovr:
        raise ShotError(f"{shots.sku}: no override from cycle {shots.override_cycle}")
    override = f"Override:{ovr[0]['id']}"
    planner = f"Planner:{ovr[0]['planner']}"
    frames = [
        Frame("path"),
        Frame("change", node=change),
        Frame("moved", edge=("MOVED", change), details=True),
        Frame("override", node=override),
        Frame("override", node=override, details=True),
        Frame("planner", node=planner, details=True),
    ]
    return frames, 1, 3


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


def page_checks(summary: str, path: dict[str, Any], shots: ViewerShotsCfg) -> list[str]:
    """Problems with the rendered summary text (empty = shot (a) and (b) content is on screen)."""
    need = [
        f"Target week {shots.week}",
        f"between cycles {shots.cycle_from} and",
        shots.cycle_to,
        f"moved this forecast {TIMES}",
        "SIMULATED",
        f"forecast of cycle {shots.override_cycle} (not the displayed forecast)",
    ]
    need += [o["label"] for o in path["overrides"] if o["cycle"] == shots.override_cycle]
    return [f"summary lacks {s!r}" for s in need if s not in summary]


def capture(data_dir: Path, out_dir: Path, shots: ViewerShotsCfg | None = None) -> dict[str, Path]:
    """Drive the viewer on `data_dir`, check the page, write shot (a), shot (b) and the GIF."""
    from PIL import Image  # noqa: PLC0415
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    shots = shots or get_config().viewer.shots
    doc = json.loads((data_dir / "paths.json").read_text(encoding="utf-8"))
    path = next((p for p in doc["paths"] if p["sku"] == shots.sku), None)
    if path is None:
        raise ShotError(f"SKU {shots.sku} is not in {data_dir / 'paths.json'}")
    frames, shot_a, shot_b = plan_frames(path, shots)

    with tempfile.TemporaryDirectory() as tmp, serve_viewer(data_dir) as url:
        pngs: list[Path] = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": shots.width, "height": shots.height})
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
            for i, f in enumerate(frames):
                args = [f.node, *(f.edge or (None, None)), f.details]
                if not page.evaluate(_SELECT_JS, args):
                    raise ShotError(f"frame {f.label}: element not found once in the graph")
                if f.node or f.edge:
                    sel = page.inner_text("#selection")
                    if f.label in ("change", "override", "planner") and "SIMULATED" not in sel:
                        raise ShotError(f"frame {f.label}: selection not labeled SIMULATED")
                page.wait_for_timeout(shots.redraw_wait_ms)
                png = Path(tmp) / f"{i:02d}_{f.label}.png"
                page.screenshot(path=str(png))
                pngs.append(png)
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
