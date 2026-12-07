"""Cypher-only explainer (design E3a): rank the logged causes of a forecast revision.

Given a forecast pair (sku, target week, cycle c1, cycle c2), `explain/change` returns the drivers
that moved most (largest |log factor| first, `horizon` excluded) plus the `base_value` row, each
with the injected Changes reachable through its source that AFFECT the SKU with
c1 < Change.cycle <= c2. The explainer walks those rows in order and lists each change once, at
the first (largest) row that carries it: that order is the cause ranking. No change on any row
means the explainer stays silent (an organic revision). OTHER has no lineage, so it never carries
a change. No LLM is involved (E3b/E3c compare LLM explainers against this one).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import relate

from forecasttrail.graph import run_query

BASE_VALUE = "base_value"  # the explain/change row carrying Cycle.base_value deltas (model)


@dataclass(frozen=True)
class Cause:
    change: str  # Change.description
    driver: str  # explain/change row that carries it (a Driver name or "base_value")
    factor: float  # that row's multiplicative factor


@dataclass(frozen=True)
class Explanation:
    sku: str
    week: str
    c1: str
    c2: str
    causes: tuple[Cause, ...]  # ranked; empty = silent

    @property
    def silent(self) -> bool:
        return not self.causes

    def top(self, k: int) -> list[str]:
        return [c.change for c in self.causes[:k]]


def rank_causes(rows: Sequence[Mapping[str, Any]]) -> tuple[Cause, ...]:
    """Causes in explain/change row order (largest |log factor| first), each change once."""
    seen: set[str] = set()
    out: list[Cause] = []
    for r in rows:
        for change in r.get("changes") or []:
            if change is None or change in seen:
                continue
            seen.add(change)
            out.append(Cause(str(change), str(r["driver"]), float(r["factor"])))
    return tuple(out)


def explain_pair(conn: relate.Connection, sku: str, week: str, c1: str, c2: str) -> Explanation:
    """Run explain/change for one forecast pair and rank its causes."""
    rows = run_query(conn, "explain/change", {"sku": sku, "week": week, "c1": c1, "c2": c2})
    return Explanation(sku, week, c1, c2, rank_causes(rows))
