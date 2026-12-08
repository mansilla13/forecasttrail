"""Planning-cycle calendar: cycle ids, as_of dates and ISO-week arithmetic (pure).

Conventions (plan §3, ADR-0007): a cycle is named after its ISO week; `as_of` is the Sunday
before that week (the last day of data the cycle sees); the cycle week itself is in progress, so
the forecast for horizon h targets cycle week + h.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from forecasttrail.config import CyclesCfg, ModelCfg


@dataclass(frozen=True)
class Cycle:
    id: str  # ISO week, e.g. "2011-W30"
    as_of: date  # last date of data visible to this cycle (Sunday before the cycle week)
    model_version: str

    @property
    def last_week(self) -> date:
        """Monday of the last complete week known at as_of (the forecast origin)."""
        return self.as_of - timedelta(days=6)


def week_monday(iso: str) -> date:
    """Monday of an ISO week id like '2011-W30'."""
    year, week = iso.split("-W")
    return date.fromisocalendar(int(year), int(week), 1)


def iso_week(day: date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def week_plus(iso: str, n: int) -> str:
    return iso_week(week_monday(iso) + timedelta(weeks=n))


def model_version(model: ModelCfg) -> str:
    """Cycle.model_version from settings.model.version_format (default lgbm-<objective>-v<n>)."""
    return model.version_format.format(objective=model.objective, version=model.version)


def planning_cycles(cycles: CyclesCfg, model: ModelCfg) -> list[Cycle]:
    """The configured cycles: `count` consecutive ISO weeks from `first`."""
    out = []
    for n in range(cycles.count):
        cid = week_plus(cycles.first, n)
        out.append(Cycle(cid, week_monday(cid) - timedelta(days=1), model_version(model)))
    return out


def forecast_id(sku: str, cycle: str, target_week: str) -> str:
    return f"{sku}:{cycle}:{target_week}"
