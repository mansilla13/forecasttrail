"""`ft data`: the thin I/O layer around the pure cleaning, aggregation and scope functions."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pandas as pd

from forecasttrail.config import ProjectConfig
from forecasttrail.ingest.clean import (
    clean_with_counts,
    customer_product,
    iso_week_monday,
    products,
    weekly_sales,
)
from forecasttrail.ingest.raw import download_raw, read_raw, sha256_file
from forecasttrail.ingest.scopes import (
    NO_SPLIT,
    TEST,
    VALIDATION,
    forecast_set,
    launch_set,
    mark_launches,
)

OUTPUTS = ("weekly_sales", "products", "customer_product", "forecast_set", "launch_set")
PROVENANCE = "provenance.json"


def output_paths(processed_dir: Path) -> dict[str, Path]:
    paths = {name: processed_dir / f"{name}.parquet" for name in OUTPUTS}
    paths["provenance"] = processed_dir / PROVENANCE
    return paths


def outputs_exist(processed_dir: Path) -> bool:
    return all(p.exists() for p in output_paths(processed_dir).values())


def build_tables(raw: pd.DataFrame, cfg: ProjectConfig) -> tuple[dict[str, pd.DataFrame], dict]:
    """Pure part of the pipeline: raw rows -> output tables + counts."""
    data, scope = cfg.data, cfg.scope
    clean, counts = clean_with_counts(raw, data.stockcode_pattern)
    weekly = weekly_sales(clean, data.week_anchor)
    cust = customer_product(clean, data.week_anchor)
    prods = products(
        clean, data.price_bands, data.price_band_weeks, cfg.analog.curve_weeks, data.week_anchor
    )
    cutoff = iso_week_monday(cfg.cycles.first)
    fset = forecast_set(weekly, scope.forecast_top_n, scope.forecast_min_weeks, before=cutoff)
    dates = cast(pd.Series, clean["invoice_date"])
    first_ts, last_ts = cast(pd.Timestamp, dates.min()), cast(pd.Timestamp, dates.max())
    launches = launch_set(prods, first_ts, last_ts, scope, data.week_anchor)
    prods = mark_launches(prods, launches)
    stats: dict[str, Any] = {
        "rows": counts,
        "rows_with_customer_id": int(clean["customer_id"].notna().sum()),
        "first_invoice": str(first_ts),
        "last_invoice": str(last_ts),
        "products": len(prods),
        "customers": int(cust["customer_id"].nunique()),
        "weeks": int(weekly["week_start"].nunique()),
        "first_week": str(weekly["week_iso"].iloc[weekly["week_start"].argmin()]),
        "last_week": str(weekly["week_iso"].iloc[weekly["week_start"].argmax()]),
        "weekly_sales_rows": len(weekly),
        "weekly_sales_rows_with_sales": int((weekly["qty"] > 0).sum()),
        "customer_product_rows": len(cust),
        "forecast_set": len(fset),
        "forecast_set_before": cutoff.date().isoformat(),
        "forecast_set_rule": {
            "top_n": scope.forecast_top_n,
            "min_weeks": scope.forecast_min_weeks,
            "cycles_first": cfg.cycles.first,
        },
        "launch_set": len(launches),
        "launch_validation": int((launches["split"] == VALIDATION).sum()),
        "launch_test": int((launches["split"] == TEST).sum()),
        "launch_other": int((launches["split"] == NO_SPLIT).sum()),
        "price_band_weeks": data.price_band_weeks,
        "price_band_counts": {
            str(k): int(v) for k, v in prods["price_band"].value_counts().sort_index().items()
        },
    }
    tables = {
        "weekly_sales": weekly,
        "products": prods,
        "customer_product": cust,
        "forecast_set": fset,
        "launch_set": launches,
    }
    return tables, stats


def run_ingest(cfg: ProjectConfig, *, force: bool = False) -> dict[str, Any] | None:
    """Download (if missing) + verify raw, clean, aggregate, write parquet and provenance.

    Returns the provenance record, or None when outputs exist and `force` is False.
    """
    processed = cfg.paths.processed_dir
    paths = output_paths(processed)
    if outputs_exist(processed) and not force:
        return None
    raw_path = download_raw(
        cfg.paths.raw_dir,
        filename=cfg.data.raw_file,
        url=cfg.data.download_url,
        expected_sha256=cfg.data.raw_sha256,
    )
    raw = read_raw(raw_path)
    tables, stats = build_tables(raw, cfg)
    processed.mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        df.to_parquet(paths[name], index=False, compression="zstd")
    mtime = datetime.fromtimestamp(raw_path.stat().st_mtime, tz=UTC)
    record: dict[str, Any] = {
        "source": f"UCI ML Repository id {cfg.data.uci_id} (Online Retail II, CC BY 4.0)",
        "raw_file": cfg.data.raw_file,
        "raw_sha256": sha256_file(raw_path),
        "sha256_pinned": bool(cfg.data.raw_sha256),
        "download_date": mtime.date().isoformat(),
        "sheet_rows": raw.attrs.get("sheet_rows", {}),
        "run_at": datetime.now(tz=UTC).isoformat(timespec="seconds"),
        **stats,
        "files": {n: paths[n].stat().st_size for n in OUTPUTS},
    }
    paths["provenance"].write_text(json.dumps(record, indent=2) + "\n")
    update_readme(cfg.paths.data_readme, record)
    return record


README_START = "<!-- provenance:start (generated by `ft data`; do not edit) -->"
README_END = "<!-- provenance:end -->"
RULE_LABELS = {
    "rule7_no_exact_duplicates": "After rule 7 (drop exact duplicate rows, runs first; ADR-0004)",
    "rule1_no_cancellations": "After rule 1 (drop cancellations)",
    "rule2_real_products": "After rule 2 (real products, stock codes upper-cased)",
    "rule3_positive_qty_price": "After rule 3 (qty > 0 and price > 0)",
    "rule4_one_description": "After rule 4 (one description per SKU, no rows dropped)",
    "rule5_customer_optional": "After rule 5 (missing Customer ID kept, no rows dropped)",
}


def provenance_markdown(record: dict[str, Any]) -> str:
    """The provenance table of data/README.md, rendered from a provenance record."""
    rule = record["forecast_set_rule"]
    sheets = "; ".join(f"{k}: {v:,}" for k, v in record["sheet_rows"].items())
    files = ", ".join(f"{k} {v / 1e6:.2f} MB" for k, v in record["files"].items())
    rows = [
        ("Run", f"{record['run_at']} (`ft data`)"),
        ("Download date", f"{record['download_date']} (raw file mtime)"),
        (
            "Raw file SHA-256",
            f"`{record['raw_sha256']}` (pinned as `data.raw_sha256`; verified on every run)",
        ),
        ("Raw rows (all sheets)", f"{record['rows']['raw']:,} ({sheets})"),
    ]
    rows += [(RULE_LABELS[k], f"{record['rows'][k]:,}") for k in RULE_LABELS]
    rows += [
        ("Rows with a Customer ID", f"{record['rows_with_customer_id']:,}"),
        ("Invoice date range", f"{record['first_invoice']} to {record['last_invoice']}"),
        (
            "Products / customers / weeks",
            f"{record['products']:,} / {record['customers']:,} / {record['weeks']:,} "
            f"({record['first_week']} to {record['last_week']})",
        ),
        (
            "`weekly_sales` rows",
            f"{record['weekly_sales_rows']:,} ({record['weekly_sales_rows_with_sales']:,} "
            "with sales)",
        ),
        ("`customer_product` rows", f"{record['customer_product_rows']:,}"),
        (
            "Forecast set",
            f"{record['forecast_set']:,} (top {rule['top_n']} by revenue among SKUs with >= "
            f"{rule['min_weeks']} selling weeks; both counted only on weeks before "
            f"{record['forecast_set_before']}, the Monday of `cycles.first` = "
            f"{rule['cycles_first']})",
        ),
        (
            "Launch set (validation / test / neither)",
            f"{record['launch_set']:,} ({record['launch_validation']:,} / "
            f"{record['launch_test']:,} / {record['launch_other']:,})",
        ),
        (
            f"`price_band` 1-{len(record['price_band_counts'])} (products per band)",
            " / ".join(f"{v:,}" for v in record["price_band_counts"].values())
            + f" (launch price over the first {record['price_band_weeks']} selling weeks)",
        ),
        ("File sizes", files),
    ]
    lines = ["| Item | Value |", "| --- | --- |", *(f"| {k} | {v} |" for k, v in rows)]
    return "\n".join(lines) + "\n"


def update_readme(readme: Path, record: dict[str, Any]) -> None:
    """Replace the generated block between the provenance markers in `readme`."""
    text = readme.read_text()
    start, end = text.find(README_START), text.find(README_END)
    if start < 0 or end < start:
        raise ValueError(
            f"{readme} has no provenance markers ({README_START!r} ... {README_END!r})"
        )
    head = text[: start + len(README_START)]
    readme.write_text(head + "\n" + provenance_markdown(record) + text[end:])
