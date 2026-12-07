"""Clean-build record: proof that a store is exactly what a full `ft build` from scratch wrote.

`ft build` with every declared step (base included, so the store was fresh or wiped) writes
`<store>.build.json` next to the store after its connection is closed: the steps and a SHA-256
fingerprint of the store's data files (manifest, node/relationship snapshots, WAL). Any later
write, from `ft build --step`, an agent's `record_override`, the two-writer demo or `relate serve`,
changes the WAL or the snapshots and so the fingerprint. `ft export` refuses a store whose record
is missing, partial or stale (ADR-0019: the committed `.rl` always comes from a clean build).
Read-only opens do not change the fingerprint (tested).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path

RECORD_VERSION = 1
_DATA_ENTRIES = (
    "manifest.json",
    "nodes",
    "relationships",
    "wal",
    ".relate/schema",
)  # no lock files


def record_path(store: Path) -> Path:
    return store.with_name(f"{store.name}.build.json")


def fingerprint(store: Path) -> str:
    """SHA-256 over the relative path and bytes of every data file of a directory store."""
    h = hashlib.sha256()
    files: list[Path] = []
    for entry in _DATA_ENTRIES:
        path = store / entry
        if path.is_file():
            files.append(path)
        elif path.is_dir():
            files.extend(p for p in path.rglob("*") if p.is_file())
    for path in sorted(files):
        h.update(str(path.relative_to(store)).encode())
        h.update(b"\0")
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


def write_build_record(store: Path, steps: Sequence[str]) -> Path:
    """Record a clean full build of `store` (call after its writer connection is closed)."""
    path = record_path(store)
    doc = {"version": RECORD_VERSION, "steps": list(steps), "fingerprint": fingerprint(store)}
    path.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    return path


def clear_build_record(store: Path) -> None:
    record_path(store).unlink(missing_ok=True)


def clean_build_problems(store: Path, required_steps: Sequence[str]) -> list[str]:
    """Why `store` is not an untouched clean full build (empty list: it is)."""
    path = record_path(store)
    if not path.is_file():
        return [f"no clean-build record {path.name}: build it from scratch with `ft build` "
                "(all steps) into a fresh store"]  # fmt: skip
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        return [f"unreadable clean-build record {path.name}: {err}"]
    problems = []
    if doc.get("steps") != list(required_steps):
        problems.append(
            f"the recorded build ran steps {doc.get('steps')}, not {list(required_steps)}"
        )
    if doc.get("fingerprint") != fingerprint(store):
        problems.append(
            "the store was written after its clean build (e.g. `ft build --step`, record_override, "
            "the two-writer demo or `relate serve`): rebuild from scratch before exporting"
        )
    return problems
