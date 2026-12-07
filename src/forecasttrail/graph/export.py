"""WP8: export the working directory store to the committed single-file store (`.rl`).

Primary path: `relate clone SOURCE DEST.rl` (Relate CLI). Fallback when the CLI is missing or the
clone fails: a caller-supplied `rebuild(target)` that rebuilds the graph straight into the `.rl`
(the CLI passes one that runs the registered build steps; ADR-0019). Either way the result is
written to a sibling `*.partial.rl` first, opened read-only, and its node and relationship counts
must equal the source's before it replaces DEST.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from forecasttrail.config import ROOT, ProjectConfig
from forecasttrail.graph.build import wipe_allowed
from forecasttrail.graph.connection import open_store
from forecasttrail.graph.queries import run_query

Counts = dict[str, dict[str, int]]

MB = 1024 * 1024


class ExportError(Exception):
    """The export could not be produced or did not verify; DEST is left untouched."""


@dataclass
class ExportResult:
    dst: Path
    method: str  # "clone" | "rebuild"
    size_bytes: int
    counts: Counts
    notes: list[str] = field(default_factory=list)

    @property
    def size_mb(self) -> float:
        return self.size_bytes / MB


def store_counts(path: Path) -> Counts:
    """Node counts by label and relationship counts by type, read through a read-only connection."""
    conn = open_store(path, read_only=True)
    try:
        nodes = {r["label"]: int(r["n"]) for r in run_query(conn, "meta/counts")}
        rels = {r["type"]: int(r["n"]) for r in run_query(conn, "meta/rel_counts")}
    finally:
        conn.close()
    return {"nodes": nodes, "relationships": rels}


def size_of(path: Path) -> int:
    """Bytes of a `.rl` file or of every file under a directory store."""
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def export_allowed(dst: Path, cfg: ProjectConfig, *, root: Path = ROOT) -> bool:
    """DEST may be the committed store or a store under tmp_stores (same rule as `--force`)."""
    committed = cfg.paths.committed_store.resolve()
    return dst.resolve() == committed or wipe_allowed(dst, cfg, root=root)


def _partial(dst: Path) -> Path:
    return dst.with_name(f"{dst.stem}.partial.rl")


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def clone_with_cli(src: Path, dst: Path, relate_exe: str) -> None:
    """`relate clone src dst` (dst ends in .rl: a single-file bundle); ExportError on failure."""
    proc = subprocess.run(
        [relate_exe, "clone", str(src), str(dst)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[:500]
        raise ExportError(f"relate clone exited {proc.returncode}: {detail}")


def export_store(
    src: Path,
    dst: Path,
    *,
    cfg: ProjectConfig,
    relate_exe: str | None = None,
    rebuild: Callable[[Path], object] | None = None,
    root: Path = ROOT,
) -> ExportResult:
    """Copy the directory store `src` to the single file `dst` and verify it (see module doc).

    `relate_exe` None means "look it up on PATH"; pass "" to skip the CLI (tests, fallback only).
    """
    if dst.suffix != ".rl":
        raise ExportError(f"destination must end in .rl: {dst}")
    if not export_allowed(dst, cfg, root=root):
        raise ExportError(
            f"refusing to write {dst}: only {cfg.paths.committed_store} or a store inside "
            f"{cfg.paths.tmp_stores}"
        )
    if not (src / "manifest.json").is_file():
        raise ExportError(f"no directory store at {src} (run `make build`)")
    exe = shutil.which("relate") if relate_exe is None else relate_exe
    partial = _partial(dst)
    _remove(partial)
    dst.parent.mkdir(parents=True, exist_ok=True)
    notes: list[str] = []
    method = ""
    if exe:
        try:
            clone_with_cli(src, partial, exe)
            method = "clone"
        except (ExportError, OSError) as err:
            notes.append(f"relate clone failed, falling back: {err}")
            _remove(partial)
    else:
        notes.append("Relate CLI not on PATH")
    if not method:
        if rebuild is None:
            raise ExportError("; ".join([*notes, "no fallback exporter given"]))
        rebuild(partial)
        method = "rebuild"
    try:
        want = store_counts(src)
        got = store_counts(partial)
        if got != want:
            raise ExportError(f"counts differ after export: source {want}, export {got}")
    except Exception:
        _remove(partial)
        raise
    _remove(dst)
    partial.replace(dst)
    return ExportResult(dst=dst, method=method, size_bytes=size_of(dst), counts=got, notes=notes)
