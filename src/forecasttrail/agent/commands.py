"""`ft` commands that mirror the planner tools (no LLM): scope, cycles, history, explain, fva,
analogs, cold-start, cypher.

Each command calls the same tool function the MCP server and the planner agent call, through a
read-only GraphWorker (`call_tool`), so there is no second code path. An out-of-scope input
prints the tool's message (it names the valid scope and points to `ft scope`) and exits 1.
Week and cycle ids are zero-padded ISO week-year strings (2011-W05, 2011-W40).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import BaseModel
from rich.console import Console
from rich.table import Table

from forecasttrail.agent.demo import (
    cold_start_tables,
    demo_store,
    explain_text,
    fva_table,
    history_table,
)
from forecasttrail.agent.tools import (
    AnalogResult,
    ChangeExplanation,
    ColdStartForecast,
    CycleList,
    CypherResult,
    ForecastHistory,
    FvaReport,
    PlannerProfile,
    Scope,
    ToolError,
)
from forecasttrail.agent.worker import GraphWorker

console = Console()

StoreOpt = Annotated[
    Path | None,
    typer.Option(help="Store to query (default: the committed .rl, else the working store)"),
]
SkuOpt = Annotated[str, typer.Option("--sku", help="Product SKU, e.g. 22139 (see `ft scope`)")]
WeekOpt = Annotated[
    str, typer.Option("--week", help="Target week, zero-padded ISO week id, e.g. 2011-W40")
]


def _with_worker[T](store: Path | None, fn: Callable[[GraphWorker], T]) -> T:
    path = demo_store(store)
    if path is None:
        console.print("[red]no store found[/] (run `make build`, or pass --store)")
        raise typer.Exit(1)
    with GraphWorker.for_store(path, read_only=True) as worker:
        try:
            return fn(worker)
        except ToolError as err:
            text = str(err).replace("call list_scope", "run `ft scope`")
            console.print(text, style="red", markup=False)
            raise typer.Exit(1) from err


def _tool[M: BaseModel](worker: GraphWorker, name: str, args: dict[str, Any], model: type[M]) -> M:
    out = worker.call_tool(name, args)
    assert isinstance(out, model)
    return out


def _page_note(label: str, page: Any) -> str:
    more = f", next page: --offset {page.next_offset}" if page.truncated else ""
    return f"{label}: {page.shown} of {page.total} shown{more}"


def scope(
    offset: Annotated[int, typer.Option(help="First item of each paged list")] = 0,
    limit: Annotated[
        int | None, typer.Option(help="Items per list (capped by [agent] scope_page_size)")
    ] = None,
    store: StoreOpt = None,
) -> None:
    """Valid inputs: forecast SKUs, cycles, horizons, weeks, launch products, planners."""
    s = _with_worker(
        store, lambda w: _tool(w, "list_scope", {"offset": offset, "limit": limit}, Scope)
    )
    console.print(
        f"Cycles: {', '.join(c.cycle for c in s.cycles)}\nHorizons: {s.horizons} (a cycle "
        f"forecasts its week + h)\nTarget weeks: {s.first_target_week}..{s.last_target_week}"
    )
    t = Table(title=_page_note("Forecast SKUs", s.forecast_skus_page))
    t.add_column("sku")
    t.add_column("description")
    for x in s.forecast_skus:
        t.add_row(x.sku, x.description or "")
    console.print(t)
    for label, items, page in (
        ("Validation launches", s.launches_validation, s.launches_validation_page),
        ("Test launches", s.launches_test, s.launches_test_page),
    ):
        lt = Table(title=_page_note(label, page))
        for col in ("sku", "description", "first sale", "cold-start forecast"):
            lt.add_column(col)
        for x in items:
            lt.add_row(x.sku, x.description or "", x.first_sale.isoformat(), str(x.cold_start))
        console.print(lt)
    pt = Table(title="Planners (all SIMULATED personas)")
    for col in ("planner", "persona", "overrides"):
        pt.add_column(col)
    for p in s.planners:
        pt.add_row(p.planner, p.persona or "", str(p.overrides))
    console.print(pt)
    console.print(s.note, style="dim", markup=False)


def cycles(store: StoreOpt = None) -> None:
    """Planning cycles with as-of dates and model versions."""
    out = _with_worker(store, lambda w: _tool(w, "list_cycles", {}, CycleList))
    t = Table(title=f"Planning cycles (latest: {out.latest})")
    for col in ("cycle", "as_of", "model_version"):
        t.add_column(col)
    for c in out.cycles:
        t.add_row(c.cycle, "" if c.as_of is None else c.as_of.isoformat(), c.model_version or "")
    console.print(t)


def history(sku: SkuOpt, week: WeekOpt, store: StoreOpt = None) -> None:
    """How the forecast for one SKU and target week changed from cycle to cycle."""
    args = {"sku": sku, "target_week": week}
    out = _with_worker(store, lambda w: _tool(w, "forecast_history", args, ForecastHistory))
    console.print(history_table(out))


def explain(  # noqa: PLR0917 - typer options
    sku: SkuOpt,
    week: WeekOpt,
    cycle_from: Annotated[str, typer.Option("--from", help="Earlier cycle, e.g. 2011-W36")],
    cycle_to: Annotated[str, typer.Option("--to", help="Later cycle, e.g. 2011-W37")],
    version: Annotated[
        str | None,
        typer.Option(
            "--version",
            help="Explainer: v1 (source-level) or v2 (week-level lineage, for comparison); "
            "default [agent] explain_default_version",
        ),
    ] = None,
    store: StoreOpt = None,
) -> None:
    """Why a forecast changed between two cycles (drivers, sources, changes, overrides)."""
    args = {
        "sku": sku,
        "target_week": week,
        "cycle_from": cycle_from,
        "cycle_to": cycle_to,
        "version": version,
    }

    def run(w: GraphWorker) -> tuple[ForecastHistory, ChangeExplanation]:
        e = _tool(w, "explain_change", args, ChangeExplanation)
        h = _tool(w, "forecast_history", {"sku": sku, "target_week": week}, ForecastHistory)
        return h, e

    h, e = _with_worker(store, run)
    console.print(explain_text(h, e))
    console.print("[dim]Injected changes and planner overrides are simulated.[/]")


def fva(
    by: Annotated[str, typer.Option("--by", help="Group by 'planner' or 'reason'")] = "planner",
    store: StoreOpt = None,
) -> None:
    """Forecast value added of planner overrides (positive = the override helped)."""

    def run(w: GraphWorker) -> tuple[FvaReport, dict[str, PlannerProfile]]:
        report = _tool(w, "fva_report", {"group_by": by}, FvaReport)
        personas: dict[str, PlannerProfile] = {}
        if by == "planner":
            for r in report.rows:
                p = w.call_tool(
                    "planner_profile", {"planner": r.group}, allowed=("planner_profile",)
                )
                assert isinstance(p, PlannerProfile)
                personas[r.group] = p
        return report, personas

    report, personas = _with_worker(store, run)
    console.print(fva_table(report, personas))


def analogs(
    sku: Annotated[str | None, typer.Option("--sku", help="Launch product SKU")] = None,
    description: Annotated[
        str | None,
        typer.Option(help="Free-text description instead of a SKU (day0; downloads a model once)"),
    ] = None,
    mode: Annotated[
        str, typer.Option(help="day0 (description, themes, price) or week1 (first-week customers)")
    ] = "day0",
    launch: Annotated[
        str | None, typer.Option(help="Launch date YYYY-MM-DD (default: the first sale)")
    ] = None,
    store: StoreOpt = None,
) -> None:
    """Existing products that resemble a new one, ranked."""
    args: dict[str, Any] = {"sku": sku, "description": description, "mode": mode}
    if launch is not None:
        args["launch"] = date.fromisoformat(launch)
    out = _with_worker(store, lambda w: _tool(w, "find_analogs", args, AnalogResult))
    t = Table(title=f"{out.mode} analogs for {out.sku or out.description!r} (launch {out.launch})")
    for col in ("sku", "description", "score", "similarity", "shared themes", "shared customers"):
        t.add_column(col, justify="left" if col in ("sku", "description") else "right")
    for a in out.analogs:
        t.add_row(
            a.sku,
            a.description or "",
            f"{a.score:.3f}",
            "" if a.sim is None else f"{a.sim:.3f}",
            "" if a.shared_themes is None else str(a.shared_themes),
            "" if a.shared_customers is None else str(a.shared_customers),
        )
    console.print(t)


def cold_start(sku: SkuOpt, store: StoreOpt = None) -> None:
    """The 8-week launch forecast of a new product and the analogs behind it."""
    out = _with_worker(
        store, lambda w: _tool(w, "cold_start_forecast", {"sku": sku}, ColdStartForecast)
    )
    for t in cold_start_tables(out):
        console.print(t)


def cypher(
    query: Annotated[str, typer.Argument(help="One read-only Cypher query (writes are rejected)")],
    store: StoreOpt = None,
) -> None:
    """Run one read-only Cypher query (row cap and timeout from [agent])."""
    out = _with_worker(store, lambda w: _tool(w, "run_cypher", {"query": query}, CypherResult))
    t = Table(
        title=f"{len(out.rows)} row(s){' (truncated at the row cap)' if out.truncated else ''}"
    )
    for col in out.columns:
        t.add_column(col)
    for r in out.rows:
        t.add_row(*(json.dumps(r[c], ensure_ascii=False) for c in out.columns))
    console.print(t)


def register(app: typer.Typer) -> None:
    """Add the tool commands to the `ft` app."""
    app.command("scope")(scope)
    app.command("cycles")(cycles)
    app.command("history")(history)
    app.command("explain")(explain)
    app.command("fva")(fva)
    app.command("analogs")(analogs)
    app.command("cold-start")(cold_start)
    app.command("cypher")(cypher)
