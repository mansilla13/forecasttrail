"""`ft` command line. Real commands land here as work packages are implemented."""

from __future__ import annotations

import platform
import shutil
import subprocess
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from forecasttrail.agent.ask import agent, agent_smoke
from forecasttrail.agent.commands import register as register_tool_commands
from forecasttrail.agent.demo import demo
from forecasttrail.agent.llm import resolve_llm
from forecasttrail.agent.writers import writers
from forecasttrail.config import get_config, get_secrets
from forecasttrail.graph import apply_schema, open_store, run_query
from forecasttrail.graph.build import StoreExistsError, prepare_store_path
from forecasttrail.graph.build_record import clear_build_record, write_build_record
from forecasttrail.ingest.pipeline import output_paths, run_ingest
from forecasttrail.steps import (
    BUILD_STEPS,
    EXPERIMENTS,
    BuildContext,
    EvalContext,
    NotImplementedSlotError,
    UnknownSlotError,
    result_path,
    write_report,
)

app = typer.Typer(help="ForecastTrail: forecasts that explain themselves (Relate by Neo4j).")
app.command()(demo)
app.command()(agent)
app.command("agent-smoke")(agent_smoke)
app.command()(writers)
register_tool_commands(app)
console = Console()

RELATE_PIN = "1.5.0"


def _relate_cli_version() -> str | None:
    exe = shutil.which("relate")
    if exe is None:
        return None
    try:
        out = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return "found, but `relate --version` failed"
    return (out.stdout or out.stderr).strip() or "found"


@app.command()
def doctor() -> None:
    """Check the environment: Python, Relate library and CLI, config, stores, keys."""
    cfg = get_config()
    secrets = get_secrets()
    table = Table(title="ForecastTrail environment", show_lines=False)
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Detail")

    py_ok = tuple(map(int, platform.python_version_tuple()[:2])) >= (3, 12)
    table.add_row("Python >= 3.12", _mark(py_ok), platform.python_version())

    lib = version("relate-db")
    table.add_row("relate-db (Python)", _mark(lib == RELATE_PIN), f"{lib} (pinned {RELATE_PIN})")

    cli = _relate_cli_version()
    table.add_row(
        "Relate CLI on PATH",
        _mark(cli is not None, warn=True),
        cli
        or "missing: needed for `serve`/`clone` (curl -sSfL https://relatedb.ai/install.sh | bash)",
    )

    try:
        conn = open_store()
        n = apply_schema(conn)
        conn.close()
        table.add_row("Schema applies (in memory)", _mark(True), f"{n} statements")
    except Exception as err:  # surface any engine error in the report
        table.add_row("Schema applies (in memory)", _mark(False), str(err)[:80])

    committed = cfg.paths.committed_store
    table.add_row("Committed store", _mark(committed.exists(), warn=True), _rel(committed))
    raw = cfg.paths.raw_dir / cfg.data.raw_file
    table.add_row("Raw dataset", _mark(raw.exists(), warn=True), _rel(raw))
    llm = resolve_llm(cfg.llm, secrets)
    table.add_row(
        f"LLM ({llm.provider}, optional)",
        _mark(llm.ready, warn=True),
        llm.status + "; `make demo` and `make writers` need no LLM",
    )
    console.print(table)


@app.command("init-store")
def init_store(path: Path | None = None) -> None:
    """Create the working directory store and apply the schema."""
    target = path or get_config().paths.working_store
    conn = open_store(target)
    n = apply_schema(conn)
    counts = run_query(conn, "meta/counts")
    conn.close()
    console.print(f"[green]Store ready[/green] at {_rel(target)}")
    console.print(f"{n} schema statements applied, {len(counts)} labels present.")


@app.command()
def data(
    force: bool = typer.Option(False, "--force", help="Rebuild even if processed files exist."),
) -> None:
    """WP1: verify/download the raw xlsx, clean it, write processed parquet + provenance."""
    cfg = get_config()
    record = run_ingest(cfg, force=force)
    if record is None:
        console.print(
            f"Processed files exist in {_rel(cfg.paths.processed_dir)}; skipping "
            "(use `ft data --force` to rebuild)."
        )
        return
    if not record["sha256_pinned"]:
        console.print(
            f"[yellow]No SHA-256 pinned.[/yellow] Set data.raw_sha256 = "
            f'"{record["raw_sha256"]}" in config/settings.toml.'
        )
    table = Table(title="Online Retail II ingest (provenance)")
    table.add_column("Item", no_wrap=True)
    table.add_column("Value", justify="right", no_wrap=True)
    for key in ("download_date", "raw_sha256"):
        table.add_row(key, str(record[key]))
    for sheet, n in record["sheet_rows"].items():
        table.add_row(f"sheet: {sheet}", f"{n:,}")
    for step, n in record["rows"].items():
        table.add_row(f"rows: {step}", f"{n:,}")
    for key in (
        "rows_with_customer_id", "first_invoice", "last_invoice",
        "products", "customers", "weeks", "first_week", "last_week", "weekly_sales_rows",
        "weekly_sales_rows_with_sales", "customer_product_rows", "forecast_set",
        "forecast_set_before", "launch_set", "launch_validation", "launch_test", "launch_other",
        "price_band_weeks",
    ):  # fmt: skip
        value = record[key]
        table.add_row(key, f"{value:,}" if isinstance(value, int) else str(value))
    for band, n in record["price_band_counts"].items():
        table.add_row(f"price_band {band}", f"{n:,}")
    paths = output_paths(cfg.paths.processed_dir)
    for name, size in record["files"].items():
        table.add_row(f"file: {_rel(paths[name])}", f"{size / 1e6:.2f} MB")
    console.print(table)


def _fail(message: str) -> typer.Exit:
    console.print(f"[red]{message}[/red]")
    return typer.Exit(1)


def _store_exists(path: Path) -> bool:
    return path.is_file() or (path.is_dir() and any(path.iterdir()))


@app.command()
def build(
    step: Annotated[
        list[str] | None,
        typer.Option(
            "--step",
            help=f"Step to run (repeatable). Default: every implemented step in order "
            f"{' -> '.join(BUILD_STEPS.names)}.",
        ),
    ] = None,
    store: Annotated[
        Path | None,
        typer.Option(
            "--store", help="Target store (default: FT_STORE, else settings.paths.working_store)."
        ),
    ] = None,
    force: bool = typer.Option(
        False,
        "--force",
        help="Wipe an existing store before the base step (only the working store or a store "
        "under stores/tmp, inside the repo).",
    ),
) -> None:
    """Build the planning graph. Steps register in forecasttrail.steps (base, cycles, ...)."""
    cfg = get_config()
    try:
        names = BUILD_STEPS.resolve(step)
    except (UnknownSlotError, NotImplementedSlotError) as err:
        raise typer.BadParameter(str(err), param_hint="--step") from err
    target = (store or cfg.paths.working_store).resolve()
    if "base" in names:
        try:
            prepare_store_path(target, force=force, cfg=cfg)
        except StoreExistsError as err:
            raise _fail(str(err)) from err
    elif force:
        raise _fail("--force wipes the store, so it is only valid when the base step runs")
    elif not _store_exists(target):
        raise _fail(f"no store at {_rel(target)}: run `ft build --step base` first")
    # only probe the other slot modules (heavy imports) when running all steps
    missing = [] if step else [n for n in BUILD_STEPS.names if n not in BUILD_STEPS.available()]
    if missing:
        console.print(f"[yellow]Not implemented yet, skipped:[/yellow] {', '.join(missing)}")
    clear_build_record(target)  # any build run changes the store: only a full build re-records
    conn = open_store(target)
    try:
        for name in names:
            console.rule(f"ft build --step {name} -> {_rel(target)}")
            ok = BUILD_STEPS.get(name)(BuildContext(cfg, target, conn, console))
            if not ok:
                raise _fail(f"step {name} failed its checks")
    finally:
        conn.close()
    if names == BUILD_STEPS.names and target.is_dir():  # every declared step, base included
        path = write_build_record(target, names)
        console.print(f"Clean full build recorded in {_rel(path)} (`ft export` requires it).")


@app.command("eval")
def eval_(
    names: Annotated[
        list[str] | None,
        typer.Argument(
            help=f"Experiments to run (default: all implemented; declared: "
            f"{', '.join(EXPERIMENTS.names)})."
        ),
    ] = None,
    llm: bool = typer.Option(
        False, "--llm", help="Planned, not implemented in this submission (runs no experiment)."
    ),
    store: Annotated[
        Path | None,
        typer.Option(
            "--store", help="Store to read (default: FT_STORE, else settings.paths.working_store)."
        ),
    ] = None,
) -> None:
    """Run experiments: each writes eval/results/<name>.csv; then eval/report.md is assembled."""
    cfg = get_config()
    try:
        chosen = EXPERIMENTS.resolve(names, llm=None if names else llm)
    except (UnknownSlotError, NotImplementedSlotError) as err:
        raise typer.BadParameter(str(err), param_hint="NAMES") from err
    results = cfg.paths.eval_dir
    results.mkdir(parents=True, exist_ok=True)
    ctx = EvalContext(cfg, (store or cfg.paths.working_store).resolve(), results, console)
    if not chosen:
        console.print("[yellow]No experiments implemented yet.[/yellow]")
    for name in chosen:
        console.rule(f"ft eval {name}")
        df = EXPERIMENTS.get(name)(ctx)
        out = result_path(results, name)
        df.to_csv(out, index=False)
        console.print(f"{name}: {len(df):,} rows -> {_rel(out)}")
    report = write_report(results, results.parent / "report.md")
    console.print(f"Report: {_rel(report)}")


def _rebuild_into(target: Path) -> None:
    """Fallback exporter (ADR-0019): run every implemented build step into `target` (.rl)."""
    cfg = get_config()
    conn = open_store(target)
    try:
        for name in BUILD_STEPS.available():
            console.rule(f"export fallback: ft build --step {name} -> {_rel(target)}")
            if not BUILD_STEPS.get(name)(BuildContext(cfg, target, conn, console)):
                raise _fail(f"step {name} failed its checks")
    finally:
        conn.close()


@app.command("export")
def export(
    store: Annotated[
        Path | None,
        typer.Option(
            "--store",
            help="Directory store to export (default: FT_STORE, else "
            "settings.paths.working_store).",
        ),
    ] = None,
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            help="Destination .rl (default: settings.paths.committed_store; "
            "otherwise only a store under stores/tmp).",
        ),
    ] = None,
    no_cli: bool = typer.Option(False, "--no-cli", help="Skip `relate clone`; use the fallback."),
) -> None:
    """WP8: directory store -> single-file .rl (relate clone; rebuild fallback), verified."""
    from forecasttrail.graph.export import ExportError, OverPcaTriggerError, export_store  # noqa: PLC0415
    from forecasttrail.graph.property_audit import parse_drop_list  # noqa: PLC0415

    cfg = get_config()
    src = (store or cfg.paths.working_store).resolve()
    dst = (out or cfg.paths.committed_store).resolve()
    drop = parse_drop_list(cfg.export.drop_properties)
    try:
        res = export_store(
            src,
            dst,
            cfg=cfg,
            clean_build_steps=BUILD_STEPS.names,
            drop=drop,
            relate_exe="" if no_cli else None,
            rebuild=_rebuild_into,
        )
    except OverPcaTriggerError as err:
        console.print(f"[red]{err}: stop and ask the owner (docs/plan.md WP8).[/red]")
        raise typer.Exit(2) from err
    except ExportError as err:
        raise _fail(str(err)) from err
    for note in res.notes:
        console.print(f"[yellow]{note}[/yellow]")
    table = Table(title=f"Export {_rel(src)} -> {_rel(dst)} ({res.method})")
    table.add_column("Kind")
    table.add_column("Name")
    table.add_column("Count", justify="right")
    for kind, counts in res.counts.items():
        for name, n in sorted(counts.items()):
            table.add_row(kind, name, f"{n:,}")
    console.print(table)
    console.print(
        f"Counts match the source. Size: {res.size_mb:.1f} MB ({res.size_bytes:,} bytes) "
        f"(limit {cfg.export.max_mb:.0f} MB, PCA trigger {cfg.export.pca_trigger_mb:.0f} MB)"
    )
    if res.size_mb > cfg.export.max_mb:
        raise _fail(f"{_rel(dst)} is over the {cfg.export.max_mb:.0f} MB limit")
    if res.size_mb > cfg.export.pca_trigger_mb:
        console.print("[red]Over the PCA trigger: stop and ask the owner (docs/plan.md WP8).[/red]")
        raise typer.Exit(2)


@app.command("audit-properties")
def audit_properties(
    store: Annotated[
        Path | None,
        typer.Option("--store", help="Store to audit (default: FT_STORE, else working store)."),
    ] = None,
    refs: bool = typer.Option(False, "--refs", help="List every referencing file."),
) -> None:
    """WP8: every stored property and who reads it; checks [export] drop_properties."""
    from forecasttrail.graph.property_audit import (  # noqa: PLC0415
        audit,
        drop_conflicts,
        parse_drop_list,
    )

    cfg = get_config()
    src = (store or cfg.paths.working_store).resolve()
    if not _store_exists(src):
        raise _fail(f"no store at {_rel(src)}")
    conn = open_store(src, read_only=True)
    try:
        items = audit(conn, cfg.paths.queries_dir)
    finally:
        conn.close()
    drop = set(parse_drop_list(cfg.export.drop_properties))
    table = Table(title=f"Property audit of {_rel(src)}")
    for col in ("Property", "Type", "n", "Status", "Export", "Read by / mentioned in"):
        table.add_column(col)
    for it in items:
        files = sorted(it.reads | it.unresolved | it.mentions)
        shown = ", ".join(files if refs else files[:3]) + (
            "" if refs or len(files) <= 3 else ", ..."
        )
        table.add_row(
            it.name,
            it.value_type,
            f"{it.n:,}",
            it.status,
            "drop" if (it.owner, it.key) in drop else "keep",
            shown or f"(written by {len(it.writes)} load queries only)",
        )
    console.print(table)
    problems = drop_conflicts(items, drop)
    for p in problems:
        console.print(f"[red]drop list conflict: {p}[/red]")
    if problems:
        raise typer.Exit(1)


@app.command("export-json")
def export_json(
    store: Annotated[
        Path | None,
        typer.Option(
            "--store",
            help="Store to read, directory or .rl (default: FT_STORE, else "
            "settings.paths.working_store).",
        ),
    ] = None,
    out: Annotated[
        Path | None, typer.Option("--out", help="Output folder (default: paths.viewer_data).")
    ] = None,
    sku: Annotated[
        list[str] | None,
        typer.Option("--sku", help="Explained-change SKU(s) to export (default: automatic picks)."),
    ] = None,
    cold_sku: Annotated[
        list[str] | None,
        typer.Option("--cold-sku", help="Cold-start launch SKU(s) (default: automatic pick)."),
    ] = None,
) -> None:
    """WP8: write the viewer's JSON subgraphs (paths, FVA, cold start) from the store."""
    from forecasttrail.graph.viewer_json import (  # noqa: PLC0415
        ViewerExportError,
        build_viewer_data,
        write_viewer_data,
    )

    cfg = get_config()
    src = (store or cfg.paths.working_store).resolve()
    if not _store_exists(src):
        raise _fail(f"no store at {_rel(src)}")
    conn = open_store(src, read_only=True)
    try:
        docs = build_viewer_data(conn, cfg, skus=sku, cold_skus=cold_sku)
    except ViewerExportError as err:
        raise _fail(str(err)) from err
    finally:
        conn.close()
    sizes = write_viewer_data(docs, (out or cfg.paths.viewer_data).resolve())
    for path, n in sizes.items():
        console.print(f"{_rel(path)}: {n / 1024:.1f} KB")
    total_mb = sum(sizes.values()) / 1_000_000
    if total_mb > cfg.viewer.max_json_mb:
        raise _fail(f"viewer JSON is {total_mb:.2f} MB, over {cfg.viewer.max_json_mb} MB")


def _mark(ok: bool, *, warn: bool = False) -> str:
    if ok:
        return "[green]ok[/green]"
    return "[yellow]todo[/yellow]" if warn else "[red]fail[/red]"


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


if __name__ == "__main__":
    app()
