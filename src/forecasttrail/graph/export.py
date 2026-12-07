"""WP8: export the working directory store to the committed single-file store (`.rl`).

Primary path: `relate clone SOURCE DEST.rl` (Relate CLI). Fallback when the CLI is missing or the
clone fails: a caller-supplied `rebuild(target)` that rebuilds the graph straight into the `.rl`
(the CLI passes one that runs the registered build steps; ADR-0019). Either way the result is
written to a sibling `*.partial.rl` first, opened read-only, and its node and relationship counts
must equal the source's (and its properties the source's minus `[export] drop_properties`)
before it replaces DEST. The source must be an untouched clean full build (graph.build_record).
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from forecasttrail.config import ROOT, ProjectConfig
from forecasttrail.graph.build import wipe_allowed
from forecasttrail.graph.build_record import clean_build_problems
from forecasttrail.graph.connection import open_store, transaction
from forecasttrail.graph.property_audit import Prop, audit, drop_conflicts
from forecasttrail.graph.queries import run_query

Counts = dict[str, dict[str, int]]

MB = 1_000_000  # decimal megabytes: the stricter reading of the 50 MB and 47 MB limits


class ExportError(Exception):
    """The export could not be produced or did not verify; DEST is left untouched."""


class OverPcaTriggerError(ExportError):
    """The export verified but is over [export] pca_trigger_mb: stop and ask the owner (plan WP8).
    DEST is left untouched."""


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


def store_properties(path: Path) -> dict[tuple[str, str, str], str]:
    """(kind, owner, key) -> value type(s) of every stored property (read-only)."""
    conn = open_store(path, read_only=True)
    try:
        out: dict[tuple[str, str, str], str] = {}
        for kind, query, col in (
            ("node", "meta/node_property_types", "label"),
            ("rel", "meta/rel_property_types", "type"),
        ):
            for r in run_query(conn, query):
                k = (kind, r[col], r["key"])
                out[k] = "|".join(sorted({*out.get(k, "").split("|"), r["value_type"]} - {""}))
    finally:
        conn.close()
    return out


def drop_properties(path: Path, drop: Sequence[Prop]) -> None:
    """Remove each (owner, key) from the store at `path` (a scratch copy), one transaction each."""
    conn = open_store(path)
    try:
        for owner, key in drop:
            for query in ("export/drop_node_property", "export/drop_rel_property"):
                with transaction(conn) as tx:
                    run_query(tx, query, {"owner": owner, "key": key})
    finally:
        conn.close()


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


def _check_lean(src: Path, dst: Path, drop: Sequence[Prop]) -> None:
    """Same counts as the source; same properties minus the drop list; dropped ones gone."""
    want, got = store_counts(src), store_counts(dst)
    if got != want:
        raise ExportError(f"counts differ after export: source {want}, export {got}")
    dropped = set(drop)
    want_props = {k: v for k, v in store_properties(src).items() if (k[1], k[2]) not in dropped}
    got_props = store_properties(dst)
    if got_props != want_props:
        diff = sorted(set(got_props.items()) ^ set(want_props.items()))
        raise ExportError(
            f"properties differ after export (expected source minus drop list): {diff}"
        )


def _preflight(
    src: Path,
    dst: Path,
    *,
    cfg: ProjectConfig,
    steps: Sequence[str],
    drop: Sequence[Prop],
    root: Path,
) -> None:
    """Refuse a bad destination, a source that is not an untouched clean build, a bad drop list."""
    if dst.suffix != ".rl":
        raise ExportError(f"destination must end in .rl: {dst}")
    if not export_allowed(dst, cfg, root=root):
        raise ExportError(
            f"refusing to write {dst}: only {cfg.paths.committed_store} or a store inside "
            f"{cfg.paths.tmp_stores}"
        )
    if not (src / "manifest.json").is_file():
        raise ExportError(f"no directory store at {src} (run `make build`)")
    if problems := clean_build_problems(src, steps):
        raise ExportError("not a clean build: " + "; ".join(problems))
    if drop:
        conn = open_store(src, read_only=True)
        try:
            conflicts = drop_conflicts(audit(conn, cfg.paths.queries_dir), drop)  # repo code
        finally:
            conn.close()
        if conflicts:
            raise ExportError("drop_properties conflicts: " + "; ".join(conflicts))


def _clone_lean(src: Path, partial: Path, exe: str, drop: Sequence[Prop]) -> None:
    """relate clone; with a drop list: clone to a scratch directory, drop there, clone again (the
    second clone writes a compacted .rl snapshot)."""
    if not drop:
        clone_with_cli(src, partial, exe)
        return
    scratch = partial.with_name(f"{partial.stem}-dir")
    _remove(scratch)
    try:
        clone_with_cli(src, scratch, exe)
        drop_properties(scratch, drop)
        clone_with_cli(scratch, partial, exe)
    finally:
        _remove(scratch)


def export_store(
    src: Path,
    dst: Path,
    *,
    cfg: ProjectConfig,
    clean_build_steps: Sequence[str],
    drop: Sequence[Prop] = (),
    relate_exe: str | None = None,
    rebuild: Callable[[Path], object] | None = None,
    root: Path = ROOT,
) -> ExportResult:
    """Copy the directory store `src` to the single file `dst` and verify it (see module doc).

    `src` must be an untouched clean full build (`clean_build_steps`, see build_record). The
    properties in `drop` are removed from the export only (never from `src`); each must be
    unreferenced per graph.property_audit. `relate_exe` None means "look it up on PATH"; pass ""
    to skip the CLI (tests, fallback only).
    """
    _preflight(src, dst, cfg=cfg, steps=clean_build_steps, drop=drop, root=root)
    exe = shutil.which("relate") if relate_exe is None else relate_exe
    partial = _partial(dst)
    _remove(partial)
    dst.parent.mkdir(parents=True, exist_ok=True)
    notes: list[str] = []
    method = ""
    if exe:
        try:
            _clone_lean(src, partial, exe, drop)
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
        if drop:  # in place: removed values stay in the bundle's WAL, so the file is not smaller
            drop_properties(partial, drop)
            notes.append("fallback drops properties in place (no compaction without the CLI)")
        method = "rebuild"
    try:
        _check_lean(src, partial, drop)
        # Size limits are checked BEFORE the partial file replaces DEST (DEST untouched on failure).
        mb = size_of(partial) / MB
        if mb > cfg.export.max_mb:
            raise ExportError(f"export is {mb:.1f} MB, over the {cfg.export.max_mb:.0f} MB limit")
        if mb > cfg.export.pca_trigger_mb:
            raise OverPcaTriggerError(
                f"export is {mb:.1f} MB, over the {cfg.export.pca_trigger_mb:.0f} MB PCA trigger"
            )
    except Exception:
        _remove(partial)
        raise
    if dst.is_dir():
        _remove(dst)
    partial.replace(dst)  # atomic for files
    got = store_counts(dst)
    return ExportResult(dst=dst, method=method, size_bytes=size_of(dst), counts=got, notes=notes)
