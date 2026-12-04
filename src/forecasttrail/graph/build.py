"""WP2: load the base graph (products, themes, customers, weeks, SOLD, BOUGHT, embeddings).

Pure row builders turn the WP1 parquet into parameter rows; `build_base` writes them through
queries/load/*.cypher (one parameterized query per file, `UNWIND $rows` batches). Every batch is
one transaction run by `with_retry`, and every load query MERGEs on unique keys, so a retried or
repeated batch never creates duplicates.
"""

from __future__ import annotations

import logging
import re
import shutil
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import relate

from forecasttrail.config import ROOT, ProjectConfig
from forecasttrail.graph.connection import RetryStats, transaction, with_retry
from forecasttrail.graph.queries import run_query
from forecasttrail.ingest.pipeline import output_paths

logger = logging.getLogger("forecasttrail.graph.build")

Embedder = Callable[[list[str]], np.ndarray]
Counts = dict[str, dict[str, int]]

# The WP1 outputs (ingest.pipeline.OUTPUTS) the base graph reads; file names come from
# ingest.pipeline.output_paths, so ingest stays the single owner of the layout.
BASE_TABLES = ("products", "weekly_sales", "customer_product", "launch_set")
_WORD = re.compile(r"[A-Z0-9]+")


@dataclass(frozen=True)
class BaseFrames:
    """The WP1 tables the base graph is built from."""

    products: pd.DataFrame
    weekly_sales: pd.DataFrame
    customer_product: pd.DataFrame
    launch_set: pd.DataFrame


def base_paths(processed_dir: Path) -> dict[str, Path]:
    """Parquet path of every table in BASE_TABLES, as written by `ft data`."""
    paths = output_paths(processed_dir)
    return {k: paths[k] for k in BASE_TABLES}


def read_frames(processed_dir: Path) -> BaseFrames:
    return BaseFrames(**{k: pd.read_parquet(p) for k, p in base_paths(processed_dir).items()})


def slice_frames(frames: BaseFrames, skus: Iterable[str]) -> BaseFrames:
    """Restrict every table to `skus` (test fixtures: a small but real store)."""
    keep = set(skus)
    return BaseFrames(
        **{
            k: getattr(frames, k)[getattr(frames, k)["sku"].isin(keep)].reset_index(drop=True)
            for k in BASE_TABLES
        }
    )


# ---------------------------------------------------------------- pure row builders


def theme_matches(products: pd.DataFrame, themes: Mapping[str, list[str]]) -> pd.DataFrame:
    """(sku, theme) pairs: a theme matches when one of its keywords is a whole word of the
    upper-cased description. Sorted, one row per pair."""
    rows: list[tuple[str, str]] = []
    for sku, desc in zip(products["sku"].tolist(), products["description"].tolist(), strict=True):
        words = set(_WORD.findall(str(desc).upper()))
        rows.extend((sku, name) for name, keys in themes.items() if words.intersection(keys))
    return pd.DataFrame(rows, columns=pd.Index(["sku", "theme"])).sort_values(
        ["sku", "theme"], ignore_index=True
    )


def _records(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Plain-Python dict rows (str/int/float/bool/date), no numpy or pandas scalars."""
    cols = {c: df[c].tolist() for c in df.columns}
    return [dict(zip(cols, vals, strict=True)) for vals in zip(*cols.values(), strict=True)]


def product_rows(frames: BaseFrames) -> list[dict[str, Any]]:
    p = frames.products
    launch = frames.launch_set["sku"].astype(str).tolist()
    df = pd.DataFrame(
        {
            "sku": p["sku"].astype(str),
            "description": p["description"].astype(str),
            "price_band": p["price_band"].astype(int),
            "launch_price": p["launch_price"].astype(float),
            "first_sale": p["first_sale"].dt.date,
            "curve_complete": p["curve_complete"].dt.date,
            "is_launch": p["sku"].isin(launch),
        }
    )
    return _records(df)


def week_rows(frames: BaseFrames) -> list[dict[str, Any]]:
    w = frames.weekly_sales.drop_duplicates("week_iso").sort_values("week_iso")
    return _records(
        pd.DataFrame({"iso": w["week_iso"].astype(str), "start": w["week_start"].dt.date})
    )


def customer_rows(frames: BaseFrames) -> list[dict[str, Any]]:
    c = frames.customer_product.drop_duplicates("customer_id").sort_values("customer_id")
    return _records(
        pd.DataFrame({"id": c["customer_id"].astype(str), "country": c["country"].astype(str)})
    )


def sold_rows(frames: BaseFrames) -> list[dict[str, Any]]:
    """weekly_sales is a dense grid: SOLD only where qty > 0."""
    s = frames.weekly_sales
    s = s[s["qty"] > 0]
    return _records(
        pd.DataFrame(
            {
                "sku": s["sku"].astype(str),
                "week_iso": s["week_iso"].astype(str),
                "qty": s["qty"].astype(int),
                "revenue": s["revenue"].astype(float),
                "price": s["price"].astype(float),
            }
        )
    )


def bought_rows(frames: BaseFrames) -> list[dict[str, Any]]:
    b = frames.customer_product
    return _records(
        pd.DataFrame(
            {
                "customer_id": b["customer_id"].astype(str),
                "sku": b["sku"].astype(str),
                "first_week": b["first_week"].astype(str),
                "qty": b["qty"].astype(int),
                "n_orders": b["n_orders"].astype(int),
            }
        )
    )


def theme_rows(themes: Mapping[str, list[str]]) -> list[dict[str, Any]]:
    return [{"name": name, "keywords": list(keys)} for name, keys in themes.items()]


def expected_counts(frames: BaseFrames, themes: Mapping[str, list[str]]) -> Counts:
    """Node counts per label and relationship counts per type implied by the parquet."""
    ws = frames.weekly_sales
    return {
        "nodes": {
            "Customer": int(frames.customer_product["customer_id"].nunique()),
            "Product": int(frames.products["sku"].nunique()),
            "Theme": len(themes),
            "Week": int(ws["week_iso"].nunique()),
        },
        "relationships": {
            "BOUGHT": len(frames.customer_product.drop_duplicates(["customer_id", "sku"])),
            "HAS_THEME": len(theme_matches(frames.products, themes)),
            "SOLD": int((ws["qty"] > 0).sum()),
        },
    }


def theme_coverage(products: pd.DataFrame, themes: Mapping[str, list[str]]) -> float:
    """Share of products with at least one theme."""
    if products.empty:
        return 0.0
    return theme_matches(products, themes)["sku"].nunique() / products["sku"].nunique()


# ---------------------------------------------------------------- writers


def _batches[T](rows: list[T], size: int) -> Iterable[list[T]]:
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def load_rows(
    conn: relate.Connection,
    query: str,
    rows: list[dict[str, Any]],
    *,
    batch_size: int,
    stats: RetryStats,
    params: Mapping[str, Any] | None = None,
) -> int:
    """Write `rows` with the named load query, one transaction (with retry) per batch."""
    for batch in _batches(rows, batch_size):
        args = {**(params or {}), "rows": batch}

        def work(args: dict[str, Any] = args) -> None:
            with transaction(conn) as tx:
                run_query(tx, query, args)

        with_retry(work, stats=stats)
    return len(rows)


@dataclass
class StepTiming:
    step: str
    rows: int
    seconds: float


@dataclass
class BuildReport:
    steps: list[StepTiming] = field(default_factory=list)
    retries: RetryStats = field(default_factory=RetryStats)
    theme_coverage: float = 0.0

    @property
    def total_s(self) -> float:
        return sum(s.seconds for s in self.steps)


def build_base(
    conn: relate.Connection,
    frames: BaseFrames,
    *,
    themes: Mapping[str, list[str]],
    embed: Embedder,
    dims: int,
    batch_size: int,
    stats: RetryStats | None = None,
) -> BuildReport:
    """Load the base graph into `conn` (schema must already be applied). Idempotent."""
    report = BuildReport(retries=stats or RetryStats())

    def step(name: str, fn: Callable[[], int]) -> None:
        t0 = time.perf_counter()
        n = fn()
        report.steps.append(StepTiming(name, n, time.perf_counter() - t0))
        logger.info("step %s: %d rows in %.1f s", name, n, report.steps[-1].seconds)

    def load(query: str, rows: list[dict[str, Any]], **params: Any) -> int:
        return load_rows(
            conn, query, rows, batch_size=batch_size, stats=report.retries, params=params
        )

    products = product_rows(frames)

    def embeddings() -> int:
        vectors = embed([r["description"] for r in products])
        if vectors.shape != (len(products), dims):
            raise ValueError(
                f"embedder returned {vectors.shape}, expected ({len(products)}, {dims})"
            )
        rows = [
            {"sku": r["sku"], "emb": v.astype(np.float32).tolist()}
            for r, v in zip(products, vectors, strict=True)
        ]
        return load("load/product_embeddings", rows, dims=dims)

    matches = theme_matches(frames.products, themes)
    step("products", lambda: load("load/products", products))
    step("embeddings", embeddings)
    step("themes", lambda: load("load/themes", theme_rows(themes)))
    step("has_theme", lambda: load("load/has_theme", _records(matches)))
    step("weeks", lambda: load("load/weeks", week_rows(frames)))
    step("customers", lambda: load("load/customers", customer_rows(frames)))
    step("sold", lambda: load("load/sold", sold_rows(frames)))
    step("bought", lambda: load("load/bought", bought_rows(frames)))
    report.theme_coverage = theme_coverage(frames.products, themes)
    return report


def store_counts(conn: relate.Connection) -> Counts:
    """Node counts per label and relationship counts per type, read from the store."""
    nodes = {r["label"]: int(r["n"]) for r in run_query(conn, "meta/counts")}
    rels = {r["type"]: int(r["n"]) for r in run_query(conn, "meta/rel_counts")}
    return {"nodes": dict(sorted(nodes.items())), "relationships": dict(sorted(rels.items()))}


# ---------------------------------------------------------------- store lifecycle


class StoreExistsError(Exception):
    """The target store already exists and --force was not given (or is not allowed there)."""


def _is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def wipe_allowed(path: Path, cfg: ProjectConfig, *, root: Path = ROOT) -> bool:
    """`--force` may delete only the working store (or inside it) or a store inside tmp_stores,
    and only strictly inside the stores folder (parent of committed_store) of the repo at `root`;
    never the stores folder itself or an ancestor of committed_store. Paths are resolved first,
    so a symlink pointing outside the stores folder is refused. The stores-folder rules matter
    because FT_STORE / --store can point the working store anywhere (ADR-0006), e.g.
    FT_STORE=data with FORCE=1."""
    target = path.resolve()
    repo = root.resolve()
    committed = cfg.paths.committed_store.resolve()
    stores = committed.parent
    if not _is_within(stores, repo) or target == stores or not _is_within(target, stores):
        return False
    if _is_within(committed, target):
        return False
    working = cfg.paths.working_store.resolve()
    tmp = cfg.paths.tmp_stores.resolve()
    if target == tmp:  # never the whole tmp folder, even if FT_STORE points the working store at it
        return False
    return _is_within(target, working) or (target != tmp and _is_within(target, tmp))


def prepare_store_path(path: Path, *, force: bool, cfg: ProjectConfig, root: Path = ROOT) -> None:
    """Make sure `path` is a fresh target: refuse an existing store unless force (and allowed)."""
    exists = path.is_file() or (path.is_dir() and any(path.iterdir()))
    if not exists:
        return
    if not force:
        raise StoreExistsError(
            f"{path} already exists; `ft build` builds from scratch (use --force to wipe it)"
        )
    if not wipe_allowed(path, cfg, root=root):
        raise StoreExistsError(
            f"refusing to wipe {path}: --force only deletes {cfg.paths.working_store} "
            f"or stores inside {cfg.paths.tmp_stores}, and only inside the stores folder "
            f"{cfg.paths.committed_store.parent} of the repo {root}"
        )
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()
