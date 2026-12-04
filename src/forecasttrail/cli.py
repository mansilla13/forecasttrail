"""`ft` command line. Real commands land here as work packages are implemented."""

from __future__ import annotations

import platform
import shutil
import subprocess
import time
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from forecasttrail.config import get_config, get_secrets, get_themes
from forecasttrail.graph import apply_schema, open_store, run_query
from forecasttrail.graph.build import (
    StoreExistsError,
    build_base,
    expected_counts,
    prepare_store_path,
    read_frames,
    store_counts,
)
from forecasttrail.ingest.pipeline import output_paths, run_ingest

app = typer.Typer(help="ForecastTrail: forecasts that explain themselves (Relate by Neo4j).")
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
    table.add_row(
        f"LLM key ({secrets.ft_llm_provider})",
        _mark(secrets.has_llm_key, warn=True),
        "set" if secrets.has_llm_key else "not set: `make demo` still works (replay)",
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


@app.command()
def build(
    step: str = typer.Option("base", "--step", help="Build step (WP2: base)."),
    store: Annotated[
        Path | None,
        typer.Option("--store", help="Target store (default: settings.paths.working_store)."),
    ] = None,
    force: bool = typer.Option(
        False,
        "--force",
        help="Wipe an existing store first (only under stores/planning or stores/tmp).",
    ),
) -> None:
    """Build the planning graph from scratch. WP2: `--step base` (schema, base, embeddings)."""
    if step != "base":
        raise typer.BadParameter(f"unknown step {step!r} (implemented: base)", param_hint="--step")
    from forecasttrail.analog import embed_descriptions  # noqa: PLC0415 - loads fastembed lazily

    cfg = get_config()
    target = (store or cfg.paths.working_store).resolve()
    try:
        prepare_store_path(target, force=force, cfg=cfg)
    except StoreExistsError as err:
        console.print(f"[red]{err}[/red]")
        raise typer.Exit(1) from err
    t0 = time.perf_counter()
    frames = read_frames(cfg.paths.processed_dir)
    themes = get_themes()
    conn = open_store(target)
    try:
        apply_schema(conn)
        report = build_base(
            conn,
            frames,
            themes=themes,
            embed=embed_descriptions,
            dims=cfg.embeddings.dimensions,
            batch_size=cfg.build.batch_size,
        )
        actual = store_counts(conn)
    finally:
        conn.close()
    total = time.perf_counter() - t0

    steps = Table(title=f"ft build --step base -> {_rel(target)}")
    for col in ("Step", "Rows", "Seconds"):
        steps.add_column(col, justify="right" if col != "Step" else "left")
    for s in report.steps:
        steps.add_row(s.step, f"{s.rows:,}", f"{s.seconds:.1f}")
    steps.add_row("total (incl. read + schema)", "", f"{total:.1f}")
    console.print(steps)
    r = report.retries
    console.print(
        f"Retries: {r.retries} (gave up {r.gave_up}, backoff {r.total_wait_s:.2f} s). "
        f"Theme coverage: {report.theme_coverage:.1%} of products have >= 1 theme."
    )
    expected = expected_counts(frames, themes)
    counts = Table(title="Counts: store vs parquet")
    for col in ("Kind", "Name", "Store", "Parquet", "OK"):
        counts.add_column(col)
    ok = True
    for kind in ("nodes", "relationships"):
        for name in sorted(set(expected[kind]) | set(actual[kind])):
            got, want = actual[kind].get(name, 0), expected[kind].get(name, 0)
            ok &= got == want
            counts.add_row(kind, name, f"{got:,}", f"{want:,}", _mark(got == want))
    console.print(counts)
    if not ok:
        raise typer.Exit(1)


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
