"""`ft demo` (`make demo`): the planner tools answer three planner questions, no LLM, no key.

Every answer comes from the same typed tools the MCP server and the optional LLM planner agent
use (agent/tools.py), run directly on a read-only store: the Cypher-only explainer
(forecast_history + explain_change), FVA by planner (simulated personas) and a cold-start
forecast with its analogs. The SKU, week, cycles and cold-start product are settings [demo].
No network: nothing here embeds text or loads a model. Registered in cli.py.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from forecasttrail.agent.tools import (
    ChangeExplanation,
    ChangeReach,
    ColdStartForecast,
    DriverChange,
    ForecastHistory,
    FvaReport,
    NamedChange,
    PlannerProfile,
    ToolError,
)
from forecasttrail.agent.worker import GraphWorker
from forecasttrail.config import DemoCfg, get_config
from forecasttrail.explain import is_remaining
from forecasttrail.fmt import fixed

console = Console()
MAX_ANALOGS = 5
PI_CAPTION = "p10-p90: nominal 80% prediction interval for actual sales (not a confidence interval)"
TIMES = "\u00d7"  # multiplication sign, as in "moved this forecast x1.18" on screen


def pct(factor: float) -> str:
    """Multiplicative factor as a signed percent change (1.139 -> '+13.9%')."""
    return f"{fixed((factor - 1.0) * 100, 1, sign=True)}%"


def effect_text(
    ratio: float | None,
    effect_cycle: str | None = None,
    cycle_to: str | None = None,
    joint_with: int = 0,
) -> str:
    """A change's counterfactual effect_ratio = value / value_cf (ADR-0023). It is on
    the forecast of the change's booking cycle `effect_cycle`: "this forecast" only when that is
    the explained forecast's cycle `cycle_to`, else the forecast where the change entered."""
    if effect_cycle is None or effect_cycle == cycle_to:
        target = "this forecast"
    else:
        target = f"the {effect_cycle} forecast (where the change entered)"
    if ratio is None or ratio == 1.0:
        return f"counterfactual effect on {target}: none measurable"
    moved = f"{TIMES}{fixed(ratio, 2)} ({pct(ratio)})"
    text = f"counterfactual effect: this change moved {target} {moved}"
    if joint_with:
        text += f", together with {joint_with} other change(s) booked in that cycle"
    return text


def driver_sentence(d: DriverChange) -> str:
    """One plain-language line per explain_change driver row (ADR-0016); its logged changes are
    listed once each by `change_sentence`."""
    if d.driver == "base_value":
        text = (
            f"model base value {pct(d.factor)}: the model changed between the cycles "
            "(a model bump moves every forecast)"
        )
    elif d.driver == "OTHER":
        text = f"all other features together {pct(d.factor)}"
    elif is_remaining(d.driver):
        text = f"{d.driver} {pct(d.factor)}"
    else:
        text = f"{d.driver} {pct(d.factor)}"
        if d.source:
            text += f" (data source: {d.source})"
    for o in d.overrides:
        text += f"\n    planner override: {o}"
    return text


def reach_text(r: ChangeReach) -> str:
    """A driver that names a change, marked by whether it reads the changed weeks (ADR-0022)."""
    if r.reads_changed_weeks is None:
        return f"{r.driver} (n/a: model change)"
    reads = (
        "reads the changed weeks" if r.reads_changed_weeks else "does not read the changed weeks"
    )
    return f"{r.driver} ({reads})"


def change_sentence(c: NamedChange, cycle_to: str | None = None) -> str:
    """A logged change once: its stored effect (labeled with the forecast it was measured on,
    `cycle_to` = the explained forecast's cycle) and the drivers that reach it."""
    via = ", ".join(reach_text(r) for r in c.reached_via)
    effect = effect_text(c.effect_ratio, c.effect_cycle, cycle_to, c.joint_with)
    return f"{c.description}\n      {effect}\n      reached via: {via}"


FREE_TEXT_COLUMNS = ("persona", "description")


def no_truncation(t: Table) -> Table:
    """Keep identifiers and numbers whole at any terminal width; only free text wraps."""
    for col in t.columns:
        if str(col.header) in FREE_TEXT_COLUMNS:
            continue
        col.no_wrap = True
        col.min_width = max([len(str(col.header)), *(len(str(c)) for c in col.cells)])
    return t


def history_table(h: ForecastHistory) -> Table:
    t = Table(
        title=f"Forecast for SKU {h.sku}, target week {h.for_target_week}, "
        "as made in each planning cycle",
        caption=PI_CAPTION,
    )
    for col in ("made in cycle", "horizon (weeks)", "forecast", "p10", "p90"):
        t.add_column(col, justify="left" if col == "made in cycle" else "right")
    for p in sorted(h.points, key=lambda p: p.made_in_cycle):
        t.add_row(
            p.made_in_cycle,
            str(p.horizon_weeks),
            fixed(p.value, 1, sep=True),
            "" if p.p10 is None else fixed(p.p10, 1, sep=True),
            "" if p.p90 is None else fixed(p.p90, 1, sep=True),
        )
    return no_truncation(t)


def explain_text(h: ForecastHistory, e: ChangeExplanation) -> str:
    values = {p.made_in_cycle: p.value for p in h.points}
    v1, v2 = values.get(e.from_cycle), values.get(e.to_cycle)
    head = f"Why did the forecast for SKU {e.sku}, target week {e.for_target_week} change from "
    head += f"the one made in cycle {e.from_cycle} to the one made in cycle {e.to_cycle}? "
    head += f"(explainer {e.version})"
    if v1 is not None and v2 is not None and v1 > 0:
        head += f"\n  {fixed(v1, 1, sep=True)} -> {fixed(v2, 1, sep=True)} units ({pct(v2 / v1)})."
    if not e.drivers:
        return head + "\n  No driver moved enough to explain (no rows from explain_change)."
    lines = [f"  {i}. {driver_sentence(d)}" for i, d in enumerate(e.drivers, 1)]
    out = [
        head,
        "  Drivers (multiplicative effects; together they give the forecast ratio):",
        *lines,
    ]
    if e.changes:
        out.append("  Logged changes (simulated):")
        out += [f"  - {change_sentence(c, e.to_cycle)}" for c in e.changes]
    return "\n".join(out)


def fva_table(report: FvaReport, personas: dict[str, PlannerProfile]) -> Table:
    by = report.group_by
    t = Table(title=f"Did planner overrides help? FVA by {by} (all planners are SIMULATED)")
    cols = (by, "persona") if by == "planner" else (by,)
    for col in (*cols, "overrides", "MAE model", "MAE final", "FVA"):
        # planner / reason names never truncate (an 80-column terminal cut "christmas_boo…")
        t.add_column(col, justify="left" if col in cols else "right", no_wrap=col == by)
    for r in report.rows:
        persona = personas.get(r.group)
        first = (
            (r.group, (persona.persona or "") if persona else "") if by == "planner" else (r.group,)
        )
        t.add_row(
            *first,
            f"{r.n:,}",
            fixed(r.mae_model, 2, sep=True),
            fixed(r.mae_final, 2, sep=True),
            fixed(r.fva, 2, sign=True, sep=True),
        )
    return no_truncation(t)


def cold_start_tables(c: ColdStartForecast) -> tuple[Table, Table]:
    curve = Table(
        title=f"Cold-start forecast for new SKU {c.sku} (launch week {c.launch_week})",
        caption=PI_CAPTION,
    )
    for col in ("week", "weeks since launch", "forecast", "p10", "p90"):
        curve.add_column(col, justify="left" if col == "week" else "right")
    for p in c.curve:
        curve.add_row(
            p.target_week,
            str(p.horizon),
            fixed(p.value, 1, sep=True),
            "" if p.p10 is None else fixed(p.p10, 1, sep=True),
            "" if p.p90 is None else fixed(p.p90, 1, sep=True),
        )
    analogs = Table(title="... built from these analog products (weights)")
    for col in ("rank", "sku", "description", "method", "weight"):
        analogs.add_column(col, justify="right" if col in ("rank", "weight") else "left")
    for a in c.analogs[:MAX_ANALOGS]:
        analogs.add_row(
            "" if a.rank is None else str(a.rank),
            a.sku,
            a.description or "",
            a.method or "",
            fixed(a.weight, 3),
        )
    return no_truncation(curve), no_truncation(analogs)


def run_demo(worker: GraphWorker, picks: DemoCfg) -> None:
    """Print the three answers. Raises ToolError when a pick is not in the store."""
    s, w = picks.sku, picks.week
    console.rule("[bold]1. Why did this forecast change?[/] (Cypher-only explainer, no LLM)")
    history = worker.call_tool("forecast_history", {"sku": s, "target_week": w})
    assert isinstance(history, ForecastHistory)
    if not history.points:
        raise ToolError(f"no forecast for SKU {s} / week {w} in this store ([demo] settings)")
    console.print(history_table(history))
    args = {"sku": s, "target_week": w, "cycle_from": picks.cycle_from, "cycle_to": picks.cycle_to}
    expl = worker.call_tool("explain_change", args)
    assert isinstance(expl, ChangeExplanation)
    console.print(explain_text(history, expl))
    console.print("[dim]Injected changes and planner overrides are simulated (ADR-0008).[/]")

    console.rule("[bold]2. Did planner overrides help?[/] (forecast value added)")
    fva = worker.call_tool("fva_report", {"group_by": "planner"})
    assert isinstance(fva, FvaReport)
    personas: dict[str, PlannerProfile] = {}
    for r in fva.rows:
        try:
            p = worker.call_tool(
                "planner_profile", {"planner": r.group}, allowed=("planner_profile",)
            )
        except ToolError:
            continue
        assert isinstance(p, PlannerProfile)
        personas[r.group] = p
    console.print(fva_table(fva, personas))
    console.print(
        "[dim]FVA = MAE(model) - MAE(model + override); positive = the override helped.[/]"
    )

    console.rule("[bold]3. What will a new product sell?[/] (analogs: vector + graph search)")
    cold = worker.call_tool("cold_start_forecast", {"sku": picks.cold_start_sku})
    assert isinstance(cold, ColdStartForecast)
    if not cold.curve:
        raise ToolError(f"no cold-start forecast for SKU {picks.cold_start_sku} ([demo] settings)")
    for table in cold_start_tables(cold):
        console.print(table)


def demo_store(store: Path | None) -> Path | None:
    """--store, else the committed .rl, else the working store (FT_STORE); None if none exist."""
    paths = get_config().paths
    for candidate in (store,) if store else (paths.committed_store, paths.working_store):
        if candidate is not None and candidate.exists():
            return candidate
    return None


def demo(
    store: Annotated[
        Path | None,
        typer.Option(help="Store to query (default: the committed .rl, else the working store)"),
    ] = None,
) -> None:
    """Explain a forecast change, show FVA and a cold-start forecast. No LLM, no API key."""
    cfg = get_config()
    path = demo_store(store)
    if path is None:
        wanted = store or cfg.paths.committed_store
        console.print(
            f"[red]store not found: {wanted}[/] (the committed store comes with the repo; "
            "otherwise run `make build`, or pass --store)"
        )
        raise typer.Exit(1)
    console.print(f"Store: {path} (read-only). No LLM: every answer is a named Cypher query.")
    with GraphWorker.for_store(path, read_only=True) as worker:
        try:
            run_demo(worker, cfg.demo)
        except ToolError as err:
            console.print(str(err), style="red", markup=False)
            raise typer.Exit(1) from err
    console.rule()
    console.print(
        "Ask your own questions: connect Claude Code to the `forecasttrail-mcp` server "
        "(README, 'MCP'), or run `make agent` with a local or hosted model."
    )
