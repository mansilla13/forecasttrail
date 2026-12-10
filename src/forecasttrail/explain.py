"""Cypher-only explainer (design E3a): rank the logged causes of a forecast revision.

Given a forecast pair (sku, target week, cycle c1, cycle c2), `explain/change` returns the drivers
that moved most (largest |log factor| first, `horizon` excluded) plus the `base_value` row, each
with the injected Changes reachable through its source that AFFECT the SKU with
c1 < Change.cycle <= c2. The explainer walks those rows in order and lists each change once, at
the first (largest) row that carries it: that order is the cause ranking. No change on any row
means the explainer stays silent (an organic revision). OTHER has no lineage, so it never carries
a change. No LLM is involved (an LLM comparison, E3b, is planned, not implemented in this
submission).

Each `changes` item is a map {description, effect, effect_cycle, joint_with} (ADR-0023): `effect`
is the change's stored counterfactual effect, (value - value_cf) / value as in ADR-0020, on the
same SKU and target week's forecast of cycle `effect_cycle` (the cycle the change was booked in,
which is the explained forecast's cycle c2 only when they are equal), or None when the store has
no MOVED edge for it (no measurable effect). `joint_with` > 0: that many other changes of the SKU
were booked in the same cycle, and the effect is their joint counterfactual.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import relate

from forecasttrail.forecast.calendar import week_monday
from forecasttrail.forecast.features import DriverReads
from forecasttrail.graph import run_query
from forecasttrail.sim import last_known_week

BASE_VALUE = "base_value"  # the explain/change row carrying Cycle.base_value deltas (model)


@dataclass(frozen=True)
class Cause:
    change: str  # Change.description
    driver: str  # explain/change row that carries it (a Driver name or "base_value")
    factor: float  # that row's multiplicative factor
    effect: float | None = None  # stored counterfactual effect (MOVED), None = none measurable
    effect_cycle: str | None = None  # cycle of the forecast the effect refers to
    joint_with: int = 0  # other changes of the SKU booked in that cycle (joint counterfactual)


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


@dataclass(frozen=True)
class ChangeItem:
    """One `changes` item of an explain/change(_lineage) row (ADR-0023)."""

    description: str
    effect: float | None  # (value - value_cf) / value; None = no MOVED edge (none measurable)
    effect_cycle: str | None  # the cycle whose forecast `effect` refers to (booking cycle)
    joint_with: int = 0  # other changes of the SKU booked in that cycle (joint counterfactual)


def change_items(row: Mapping[str, Any]) -> list[ChangeItem]:
    """The changes listed on an explain/change(_lineage) row."""
    out: list[ChangeItem] = []
    for item in row.get("changes") or []:
        if item is None or item.get("description") is None:
            continue
        effect, cycle = item.get("effect"), item.get("effect_cycle")
        out.append(
            ChangeItem(
                str(item["description"]),
                None if effect is None else float(effect),
                None if cycle is None else str(cycle),
                int(item.get("joint_with") or 0),
            )
        )
    return out


def change_descriptions(row: Mapping[str, Any]) -> list[str]:
    """Descriptions of the changes listed on an explain/change(_lineage) row."""
    return [i.description for i in change_items(row)]


@dataclass(frozen=True)
class ChangeReach:
    """One explain row (driver) that names a change."""

    driver: str  # Driver name or "base_value"
    factor: float  # that row's multiplicative factor
    # The change ALTERS a week inside this driver's read window for the later forecast (ADR-0022
    # lineage: features.DriverReads.contains, the week test of explain/change_lineage, without
    # its |delta| > eps materiality floor). False for drivers with no read window (sku_age,
    # calendar, theme_momentum, OTHER). None on the base_value row: a model change has no weeks.
    reads_changed_weeks: bool | None


@dataclass(frozen=True)
class GroupedChange:
    """A named change once, with the drivers that reach it: those that read the changed weeks
    first, then the rest, each group largest |log factor| first."""

    item: ChangeItem
    reached_via: tuple[ChangeReach, ...]


def week_readers(
    alters: Sequence[Mapping[str, Any]], reads: Sequence[Mapping[str, Any]], c2: str
) -> dict[str, set[str]]:
    """Change description -> the drivers whose read window (explain/driver_reads rows) holds a
    week the change ALTERS (explain/change_alters rows: description, horizon, weeks) for the
    forecast of cycle `c2`. Window maths: features.DriverReads.contains on offsets from c2's last
    known week (sim.last_known_week), as E3a's lineage analysis does."""
    windows = {
        str(r["name"]): DriverReads(str(r["read_anchor"]), int(r["read_from"]), int(r["read_to"]))
        for r in reads
        if r.get("read_anchor") is not None
    }
    origin = last_known_week(c2)
    out: dict[str, set[str]] = {}
    for r in alters:
        offsets = [(week_monday(str(w)) - origin).days // 7 for w in r.get("weeks") or []]
        h = int(r["horizon"])
        out[str(r["description"])] = {
            d for d, win in windows.items() if any(win.contains(o, h) for o in offsets)
        }
    return out


def change_week_readers(conn: relate.Connection, params: Mapping[str, Any]) -> dict[str, set[str]]:
    """week_readers for one pair (params sku, week, c1, c2) from the store."""
    alters = run_query(
        conn, "explain/change_alters", {k: params[k] for k in ("sku", "week", "c1", "c2")}
    )
    return week_readers(alters, run_query(conn, "explain/driver_reads"), str(params["c2"]))


def group_changes(
    rows: Sequence[Mapping[str, Any]], readers: Mapping[str, set[str]]
) -> list[GroupedChange]:
    """Presentation of explain/change(_lineage) `rows` by change instead of by driver: each
    change once (by description, in cause-ranking order, as `rank_causes`), with every row that
    names it. `readers` = week_readers of the same pair."""
    ranked = sorted(rows, key=lambda r: (-abs(math.log(float(r["factor"]))), str(r["driver"])))
    items: dict[str, ChangeItem] = {}
    via: dict[str, list[ChangeReach]] = {}
    for r in ranked:
        driver = str(r["driver"])
        for i in change_items(r):
            items.setdefault(i.description, i)
            reads = None if driver == BASE_VALUE else driver in readers.get(i.description, set())
            if all(x.driver != driver for x in via.setdefault(i.description, [])):
                via[i.description].append(ChangeReach(driver, float(r["factor"]), reads))

    # readers first, then the rest; sorted() is stable, so each group keeps |log factor| order
    def readers_first(c: ChangeReach) -> bool:
        return c.reads_changed_weeks is not True

    return [GroupedChange(items[d], tuple(sorted(via[d], key=readers_first))) for d in items]


def effect_ratio(effect: float | None) -> float | None:
    """value / value_cf from a stored effect (value - value_cf) / value (ADR-0023)."""
    if effect is None or effect >= 1.0:
        return None
    return 1.0 / (1.0 - effect)


def rank_causes(rows: Sequence[Mapping[str, Any]]) -> tuple[Cause, ...]:
    """Causes in explain/change row order (largest |log factor| first), each change once."""
    seen: set[str] = set()
    out: list[Cause] = []
    for r in rows:
        for i in change_items(r):
            if i.description in seen:
                continue
            seen.add(i.description)
            cause = Cause(i.description, str(r["driver"]), float(r["factor"]), i.effect,
                          i.effect_cycle, i.joint_with)  # fmt: skip
            out.append(cause)
    return tuple(out)


def explain_pair(conn: relate.Connection, sku: str, week: str, c1: str, c2: str) -> Explanation:
    """Run explain/change for one forecast pair and rank its causes."""
    rows = run_query(conn, "explain/change", {"sku": sku, "week": week, "c1": c1, "c2": c2})
    return Explanation(sku, week, c1, c2, rank_causes(rows))


def explain_pair_lineage(  # noqa: PLR0917
    conn: relate.Connection, sku: str, week: str, c1: str, c2: str, eps: float
) -> Explanation:
    """Run explain/change_lineage (week-level lineage, ADR-0022; eps = explain.lineage_epsilon)
    for one forecast pair and rank its causes. Same columns as explain/change. Scored by E3a
    as the second arm only; callers keep `explain_pair` until ADR-0022's criteria pass."""
    params = {"sku": sku, "week": week, "c1": c1, "c2": c2, "eps": eps}
    return Explanation(sku, week, c1, c2, rank_causes(lineage_rows(conn, params)))


def lineage_rows(conn: relate.Connection, params: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Raw explain/change_lineage rows (driver, factor, source, changes, overrides)."""
    return [dict(r) for r in run_query(conn, "explain/change_lineage", dict(params))]


# ------------------------------------------------------------------ completeness (ADR-0016 note)
# explain/change returns the top 3 drivers by |delta| (horizon excluded) and base_value. The
# stored decomposition is exact: log(Forecast.value) = Cycle.base_value + sum of the forecast's
# stored DRIVEN_BY.shap (OTHER = the SHAP of the features outside its stored top drivers). So the
# drivers explain/change leaves out account for the rest of the move, and one row combining them
# makes the returned factors multiply to value(c2) / value(c1). Presentation only: E3a and the
# query are unchanged (the row has no source and no changes, so it never ranks a cause).
# The row's driver label names the drivers it combines (owner's wording, 10 Dec), so it can never
# be confused with OTHER: "remaining stored drivers: lag_52, rolling_12 (combined)".
REMAINING = "remaining stored drivers"  # label prefix; is_remaining() tests a row's driver


def remaining_label(names: Sequence[str]) -> str:
    """The remaining row's driver label for the drivers it combines (sorted by the caller)."""
    return f"{REMAINING}: {', '.join(names) or 'none'} (combined)"


def is_remaining(driver: str) -> bool:
    """True for the remaining row's driver label (no Driver name contains a colon)."""
    return driver.startswith(f"{REMAINING}: ")


def remaining_row(
    rows: Sequence[Mapping[str, Any]], v1: float, v2: float, stored: Sequence[str]
) -> dict[str, Any]:
    """The row completing explain/change `rows` to the forecast ratio v2 / v1, labeled
    remaining_label(combines): factor =
    (v2 / v1) / product of the rows' factors; `combines` = the stored drivers of either forecast
    (`stored`, explain/pair_forecasts) that no row names, horizon included, sorted. Source None,
    no changes; overrides as on the other rows (the overrides of the later forecast)."""
    shown = {str(r["driver"]) for r in rows}
    log_rest = math.log(v2) - math.log(v1) - sum(math.log(float(r["factor"])) for r in rows)
    overrides = list(rows[0].get("overrides") or []) if rows else []
    combines = sorted({str(d) for d in stored} - shown)
    return {
        "driver": remaining_label(combines),
        "factor": math.exp(log_rest),
        "source": None,
        "changes": [],
        "overrides": overrides,
        "combines": combines,
    }


def complete_rows(
    conn: relate.Connection, rows: Sequence[Mapping[str, Any]], params: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """explain/change(_lineage) `rows` for one pair (params sku, week, c1, c2) plus the
    `remaining_row` from explain/pair_forecasts, so the factors multiply to value(c2) / value(c1).
    Rows unchanged (and no row added) when there are none, or when either forecast is missing
    or not positive."""
    out = [dict(r) for r in rows]
    if not out:
        return out
    pair = run_query(
        conn, "explain/pair_forecasts", {k: params[k] for k in ("sku", "week", "c1", "c2")}
    )
    value = {str(r["cycle"]): r["value"] for r in pair}
    v1, v2 = value.get(str(params["c1"])), value.get(str(params["c2"]))
    if v1 is None or v2 is None or v1 <= 0 or v2 <= 0:
        return out
    stored = [d for r in pair for d in r["drivers"] or [] if d is not None]
    return [*out, remaining_row(out, float(v1), float(v2), stored)]
