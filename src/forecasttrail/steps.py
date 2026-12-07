"""Registries for `ft build` steps and `ft eval` experiments (the SEAM, docs/plan.md).

Every step and experiment has a **slot** declared here once, with the module that implements it.
A track adds its code by creating that module and decorating one function; it never edits this
file, cli.py or the Makefile, so parallel tracks do not conflict at merge.

    # src/forecasttrail/forecast/step.py  (Track A, WP3)
    from forecasttrail.steps import BuildContext, build_step

    @build_step("cycles")
    def cycles(ctx: BuildContext) -> bool:
        ...  # write to ctx.conn; return False to make `ft build` exit 1

    # src/forecasttrail/experiments/e4.py  (Track B, WP6)
    from forecasttrail.steps import EvalContext, experiment

    @experiment("e4")
    def e4(ctx: EvalContext) -> pd.DataFrame:
        ...  # returned rows are written to eval/results/e4.csv

The registry imports a slot's module only when the slot is used; a slot whose module does not
exist yet is "not implemented": `ft build` with no --step and `ft eval` with no names skip it;
`ft build --step <name>` / `ft eval <name>` fail with an error naming the module to create.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
import relate
from rich.console import Console

from forecasttrail.config import ProjectConfig


@dataclass(frozen=True)
class Slot:
    name: str
    module: str  # importing this module registers the slot's function
    owner: str  # work package, for messages
    llm: bool = False  # experiments only: needs an API key (`ft eval --llm`)


class UnknownSlotError(KeyError):
    """A name that is not declared in the registry."""

    def __str__(self) -> str:
        return str(self.args[0])


class NotImplementedSlotError(LookupError):
    """A declared slot whose module does not exist yet (or registers nothing)."""


class Registry[F: Callable[..., Any]]:
    """Name -> function, in a fixed declared order. Functions register with `register(name)`."""

    def __init__(self, kind: str, slots: Sequence[Slot]) -> None:
        self.kind = kind
        self.slots = {s.name: s for s in slots}
        self._funcs: dict[str, F] = {}

    @property
    def names(self) -> list[str]:
        return list(self.slots)

    def register(self, name: str) -> Callable[[F], F]:
        if name not in self.slots:
            raise UnknownSlotError(
                f"{self.kind} {name!r} is not declared in forecasttrail.steps "
                f"(declared: {', '.join(self.slots)})"
            )

        def deco(fn: F) -> F:
            previous = self._funcs.get(name)
            if previous is not None and previous is not fn:
                raise ValueError(f"{self.kind} {name!r} registered twice")
            self._funcs[name] = fn
            return fn

        return deco

    def _import(self, slot: Slot) -> bool:
        """Import the slot's module; False if the module itself does not exist."""
        try:
            importlib.import_module(slot.module)
        except ModuleNotFoundError as err:
            if err.name is not None and (
                err.name == slot.module or slot.module.startswith(err.name + ".")
            ):
                return False  # the slot's module (or its package) is missing: not implemented
            raise  # a missing dependency inside an existing module is a real error
        return True

    def get(self, name: str) -> F:
        slot = self.slots.get(name)
        if slot is None:
            raise UnknownSlotError(
                f"unknown {self.kind} {name!r} (declared: {', '.join(self.slots)})"
            )
        if name not in self._funcs:
            self._import(slot)
        if name not in self._funcs:
            raise NotImplementedSlotError(
                f"{self.kind} {name!r} is not implemented yet ({slot.owner}: module "
                f"{slot.module} must register it with @{_DECORATOR[self.kind]}({name!r}))"
            )
        return self._funcs[name]

    def available(self, *, llm: bool | None = None) -> list[str]:
        """Implemented names in declared order (optionally only llm / non-llm slots)."""
        out = []
        for slot in self.slots.values():
            if llm is not None and slot.llm != llm:
                continue
            if slot.name in self._funcs or (self._import(slot) and slot.name in self._funcs):
                out.append(slot.name)
        return out

    def resolve(self, names: Sequence[str] | None, *, llm: bool | None = None) -> list[str]:
        """Names to run: the given ones (validated, in declared order) or all available."""
        if not names:
            return self.available(llm=llm)
        for name in names:
            self.get(name)  # raises for unknown / not implemented
        return [n for n in self.slots if n in set(names)]


# ---------------------------------------------------------------- `ft build`


@dataclass
class BuildContext:
    """What a build step gets. `conn` is the single writable connection to `store`."""

    cfg: ProjectConfig
    store: Path
    conn: relate.Connection
    console: Console


BuildStep = Callable[[BuildContext], bool]

# Declared order = run order of `ft build` without --step.
BUILD_STEPS = Registry[BuildStep](
    "build step",
    [
        Slot("base", "forecasttrail.graph.base_step", "WP2"),
        Slot("cycles", "forecasttrail.forecast.step", "WP3"),
        Slot("simulation", "forecasttrail.sim.step", "WP4"),
        Slot("analogs", "forecasttrail.analog.step", "WP6"),
    ],
)


def build_step(name: str) -> Callable[[BuildStep], BuildStep]:
    """Decorator: register `fn(ctx: BuildContext) -> bool` as build step `name`."""
    return BUILD_STEPS.register(name)


# ---------------------------------------------------------------- `ft eval`


@dataclass
class EvalContext:
    """What an experiment gets. Open the store read-only with `ctx.read_store()`."""

    cfg: ProjectConfig
    store: Path
    results_dir: Path
    console: Console

    @contextmanager
    def read_store(self) -> Iterator[relate.Connection]:
        from forecasttrail.graph import open_store  # noqa: PLC0415 - avoid an import cycle

        conn = open_store(self.store, read_only=True)
        try:
            yield conn
        finally:
            conn.close()


Experiment = Callable[[EvalContext], pd.DataFrame]

# Declared order = run order of `ft eval`. Modules live in the forecasttrail.experiments package.
EXPERIMENTS = Registry[Experiment](
    "experiment",
    [
        Slot("e1", "forecasttrail.experiments.e1", "WP5"),
        Slot("e2", "forecasttrail.experiments.e2", "WP5"),
        Slot("e3a", "forecasttrail.experiments.e3a", "WP5"),
        Slot("fva", "forecasttrail.experiments.fva", "WP5"),
        Slot("e4", "forecasttrail.experiments.e4", "WP6"),
        Slot("e3b", "forecasttrail.experiments.e3_llm", "WP8", llm=True),
        Slot("e3c", "forecasttrail.experiments.e3_llm", "WP8", llm=True),
    ],
)


def experiment(name: str) -> Callable[[Experiment], Experiment]:
    """Decorator: register `fn(ctx: EvalContext) -> DataFrame` as experiment `name`."""
    return EXPERIMENTS.register(name)


def result_path(results_dir: Path, name: str) -> Path:
    return results_dir / f"{name}.csv"


def write_report(results_dir: Path, report: Path) -> Path:
    """eval/report.md: every result CSV in results_dir with its row count, then one section per
    experiment rendered from its CSV (forecasttrail.experiments.report, WP5)."""
    from forecasttrail.experiments.report import sections  # noqa: PLC0415 - keep steps light

    lines = [
        "# ForecastTrail evaluation report",
        "",
        "Generated by `make eval` (`ft eval`). README numbers come only from this file.",
        "",
        "| Experiment | Result file | Rows |",
        "| --- | --- | --- |",
    ]
    for csv in sorted(results_dir.glob("*.csv")):
        n = len(pd.read_csv(csv))
        shown = csv.relative_to(report.parent) if csv.is_relative_to(report.parent) else csv
        lines.append(f"| {csv.stem} | `{shown}` | {n} |")
    lines += sections(results_dir)
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


_DECORATOR = {"build step": "build_step", "experiment": "experiment"}
