"""Merge EXPLAIN parameters from every tests/params_*.py module (each exports `PARAMS: dict`).

Tracks add a `tests/params_<name>.py` file instead of editing a shared dict. Keys must agree:
the same key with a different value in two modules raises. `rows` is special: each module gives
a one-row list, and the rows' keys are merged into one row under the same rule (load queries
EXPLAIN against a row carrying every key).
"""

from __future__ import annotations

import importlib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

TESTS_DIR = Path(__file__).resolve().parent


def merge_params(sources: Iterable[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    owner: dict[str, str] = {}
    row: dict[str, Any] = {}
    row_owner: dict[str, str] = {}
    for name, params in sources:
        for key, value in params.items():
            if key == "rows":
                for r in value:
                    for k, v in r.items():
                        if k in row and row[k] != v:
                            raise ValueError(
                                f"rows key {k!r}: {row_owner[k]} has {row[k]!r}, {name} has {v!r}"
                            )
                        row.setdefault(k, v)
                        row_owner.setdefault(k, name)
                continue
            if key in merged and merged[key] != value:
                raise ValueError(
                    f"param {key!r}: {owner[key]} has {merged[key]!r}, {name} has {value!r}"
                )
            merged.setdefault(key, value)
            owner.setdefault(key, name)
    if row:
        merged["rows"] = [row]
    return merged


def collect_params() -> dict[str, Any]:
    modules = sorted(p.stem for p in TESTS_DIR.glob("params_*.py"))
    return merge_params((m, importlib.import_module(f"tests.{m}").PARAMS) for m in modules)
