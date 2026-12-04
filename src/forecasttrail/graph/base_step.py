"""`ft build --step base` (WP2): schema, base graph, embeddings, counts vs parquet."""

from __future__ import annotations

import time

from rich.table import Table

from forecasttrail.config import get_themes
from forecasttrail.graph.build import build_base, expected_counts, read_frames, store_counts
from forecasttrail.graph.schema import apply_schema
from forecasttrail.steps import BuildContext, build_step


@build_step("base")
def base(ctx: BuildContext) -> bool:
    """Load the base graph into ctx.conn and check counts against the parquet."""
    from forecasttrail.analog import embed_descriptions  # noqa: PLC0415 - loads fastembed lazily

    cfg, console = ctx.cfg, ctx.console
    t0 = time.perf_counter()
    frames = read_frames(cfg.paths.processed_dir)
    themes = get_themes()
    apply_schema(ctx.conn)
    report = build_base(
        ctx.conn,
        frames,
        themes=themes,
        embed=embed_descriptions,
        dims=cfg.embeddings.dimensions,
        batch_size=cfg.build.batch_size,
    )
    actual = store_counts(ctx.conn)
    total = time.perf_counter() - t0

    steps = Table(title="ft build --step base")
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
            mark = "[green]ok[/green]" if got == want else "[red]fail[/red]"
            counts.add_row(kind, name, f"{got:,}", f"{want:,}", mark)
    console.print(counts)
    return ok
