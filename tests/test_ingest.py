"""WP1/WP1.1: one test per cleaning rule on hand-made frames, purity, scopes, raw file handling."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from forecasttrail.config import ProjectConfig, ScopeCfg, get_config
from forecasttrail.ingest import (
    clean_transactions,
    customer_product,
    download_raw,
    forecast_set,
    launch_set,
    mark_launches,
    products,
    weekly_sales,
)
from forecasttrail.ingest.clean import (
    PRODUCT_COLUMNS,
    RULE_STEPS,
    clean_with_counts,
    drop_cancellations,
    drop_exact_duplicates,
    drop_non_positive,
    iso_week_monday,
    keep_real_products,
    launch_window,
    normalize_customer,
    one_description_per_sku,
    price_bands,
    standardize_columns,
    week_start,
    weighted_median,
)
from forecasttrail.ingest.pipeline import (
    OUTPUTS,
    README_END,
    README_START,
    build_tables,
    outputs_exist,
    provenance_markdown,
    run_ingest,
)
from forecasttrail.ingest.raw import ChecksumError, read_raw, sha256_file

CFG = get_config()
PATTERN = CFG.data.stockcode_pattern
ANCHOR = CFG.data.week_anchor


def raw_rows(*rows: tuple) -> pd.DataFrame:
    """Rows in source layout: Invoice, StockCode, Description, Quantity, InvoiceDate, Price,
    Customer ID, Country."""
    cols = [
        "Invoice",
        "StockCode",
        "Description",
        "Quantity",
        "InvoiceDate",
        "Price",
        "Customer ID",
        "Country",
    ]
    df = pd.DataFrame(list(rows), columns=pd.Index(cols))
    df["InvoiceDate"] = pd.to_datetime(df["InvoiceDate"])
    df["Customer ID"] = df["Customer ID"].astype("float64")
    return df


def row(
    *,
    invoice: str = "500001",
    sku: str = "85123A",
    desc: str | None = "WHITE HANGING HEART",
    qty: int = 1,
    date: str = "2010-03-03 10:00",
    price: float = 2.55,
    cust: float | None = 13085.0,
    country: str = "United Kingdom",
) -> tuple:
    return (invoice, sku, desc, qty, date, price, cust, country)


def std(*rows: tuple) -> pd.DataFrame:
    return standardize_columns(raw_rows(*rows))


# ---------------------------------------------------------------- rules 1-7


def test_rule7_drops_exact_duplicate_rows_only() -> None:
    raw = raw_rows(
        row(invoice="500001", qty=2),
        row(invoice="500001", qty=2),  # exact duplicate: dropped
        row(invoice="500001", qty=3),  # differs in one column: kept
        row(invoice="500001", qty=2, cust=None),  # differs in Customer ID: kept
        row(invoice="500001", qty=2, cust=None),  # duplicate of the row above: dropped
        row(invoice="500001 ", qty=2),  # differs before trimming: not an exact duplicate
    )
    out = drop_exact_duplicates(raw)
    assert out.index.tolist() == [0, 2, 3, 5]  # first occurrence kept
    # through the full cleaning: the duplicated line is counted once, not twice
    clean = clean_transactions(raw, PATTERN)
    assert len(clean) == 4
    assert weekly_sales(clean, ANCHOR)["qty"].sum() == 2 + 3 + 2 + 2
    cp = customer_product(clean, ANCHOR)
    assert cp["qty"].tolist() == [2 + 3 + 2]


def test_rule1_drops_cancellations() -> None:
    df = std(row(invoice="500001"), row(invoice="C500002", qty=-1), row(invoice="A500003"))
    out = drop_cancellations(df)
    assert out["invoice"].tolist() == ["500001", "A500003"]


def test_rule2_keeps_only_real_products() -> None:
    codes = ["85123A", "21232", "72349b", "POST", "M", "BANK CHARGES", "gift_0001_20", "DCGS0058"]
    df = std(*(row(sku=c) for c in codes))
    out = keep_real_products(df, PATTERN)
    # lower-case suffixes are the same product as their upper-case twin
    assert out["sku"].tolist() == ["85123A", "21232", "72349B"]


@pytest.mark.parametrize(
    ("qty", "price", "kept"),
    [(1, 1.0, True), (0, 1.0, False), (-3, 1.0, False), (2, 0.0, False), (2, -11.0, False)],
)
def test_rule3_drops_non_positive_qty_or_price(qty: int, price: float, kept: bool) -> None:
    out = drop_non_positive(std(row(qty=qty, price=price)))
    assert (len(out) == 1) is kept


def test_rule4_one_description_per_sku() -> None:
    df = std(
        row(sku="A1", desc=" heart lamp "),
        row(sku="A1", desc="HEART LAMP"),
        row(sku="A1", desc="Heart Lamp Large"),
        row(sku="A1", desc=None),
        row(sku="B2", desc="zebra"),
        row(sku="B2", desc="apple"),  # tie: alphabetical first wins
    )
    out = one_description_per_sku(df)
    assert out["description"].tolist() == ["HEART LAMP"] * 4 + ["APPLE"] * 2
    assert len(out) == len(df)


def test_rule5_missing_customer_counts_for_sales_not_customers() -> None:
    df = std(row(sku="11111", qty=3, cust=13085.0), row(sku="11111", qty=5, cust=None))
    out = normalize_customer(df)
    assert len(out) == 2
    assert out["customer_id"].tolist()[0] == "13085"
    assert pd.isna(out["customer_id"].iloc[1])
    clean = clean_transactions(
        raw_rows(row(sku="11111", qty=3), row(sku="11111", qty=5, cust=None))
    )
    assert weekly_sales(clean, ANCHOR)["qty"].sum() == 8
    cp = customer_product(clean, ANCHOR)
    assert cp["customer_id"].tolist() == ["13085"]
    assert cp["qty"].tolist() == [3]


def test_rule6_weekly_iso_aggregation_and_price() -> None:
    clean = clean_transactions(
        raw_rows(
            # Sun 2010-01-03 is in ISO week 2009-W53 (starts Mon 2009-12-28)
            row(sku="11111", qty=1, date="2010-01-03 12:00", price=1.0),
            # Mon 2010-01-04 starts 2010-W01: weighted median of {2.0 x 1, 3.0 x 5} is 3.0
            row(sku="11111", qty=1, date="2010-01-04 09:00", price=2.0),
            row(sku="11111", qty=5, date="2010-01-10 23:00", price=3.0),
            # no sales in 2010-W02; 2010-W03 sells again
            row(sku="11111", qty=2, date="2010-01-18 09:00", price=4.0),
            row(sku="22222", qty=1, date="2010-01-12 09:00", price=9.0),
        )
    )
    w = weekly_sales(clean, ANCHOR)
    assert list(w.columns) == ["sku", "week_iso", "week_start", "qty", "revenue", "price"]
    a = w.loc[w["sku"] == "11111"]
    assert a["week_iso"].tolist() == ["2009-W53", "2010-W01", "2010-W02", "2010-W03"]
    assert (a["week_start"].dt.weekday == 0).all()
    assert a["qty"].tolist() == [1, 6, 0, 2]
    assert a["revenue"].tolist() == [1.0, 17.0, 0.0, 8.0]
    assert a["price"].tolist() == [1.0, 3.0, 3.0, 4.0]  # W02 forward-filled
    # SKU rows start at the SKU's first sale week and run to the last data week
    assert w.loc[w["sku"] == "22222", "week_iso"].tolist() == ["2010-W02", "2010-W03"]


def test_rule6_requires_monday_anchor() -> None:
    with pytest.raises(ValueError, match="Monday"):
        week_start(pd.Series(pd.to_datetime(["2010-01-01"])), "W-SUN")


def test_weighted_median_is_lower_median_by_weight() -> None:
    df = pd.DataFrame(
        {"k": ["a"] * 3 + ["b"] * 2, "p": [1.0, 2.0, 3.0, 5.0, 7.0], "w": [1, 1, 1, 1, 1]}
    )
    med = weighted_median(df, ["k"], "p", "w")
    assert med.to_dict() == {"a": 2.0, "b": 5.0}


# ---------------------------------------------------------------- purity and counts


def sample_raw() -> pd.DataFrame:
    return raw_rows(
        row(invoice="500001", sku="85123a", desc="heart"),
        row(invoice="500001", sku="85123a", desc="heart"),  # exact duplicate (rule 7)
        row(invoice="C500002", qty=-1),
        row(invoice="500003", sku="POST", price=18.0),
        row(invoice="500004", sku="21232", qty=0),
        row(invoice="500005", sku="21232", desc="Cake Stand", cust=None),
        row(invoice="500006", sku="85123A", desc="HEART", date="2010-03-10 10:00"),
    )


def test_clean_transactions_is_pure() -> None:
    raw = sample_raw()
    before = raw.copy(deep=True)
    first = clean_transactions(raw, PATTERN)
    second = clean_transactions(raw, PATTERN)
    pd.testing.assert_frame_equal(raw, before)
    pd.testing.assert_frame_equal(first, second)


def test_clean_counts_follow_rule_order() -> None:
    clean, counts = clean_with_counts(sample_raw(), PATTERN)
    assert list(counts) == ["raw", *RULE_STEPS]
    # rule 7 runs first, on the source rows, so the rule 1-5 counts are net of duplicates
    assert RULE_STEPS[0] == "rule7_no_exact_duplicates"
    assert list(counts.values()) == [7, 6, 5, 4, 3, 3, 3]
    assert len(clean) == 3
    assert list(clean.columns) == [
        "invoice", "sku", "description", "qty", "invoice_date", "price", "customer_id", "country",
    ]  # fmt: skip


# ---------------------------------------------------------------- products and customers


def test_customer_product_schema_and_country() -> None:
    clean = clean_transactions(
        raw_rows(
            row(invoice="1", cust=1.0, country="France", qty=2),
            row(invoice="1", cust=1.0, country="France", qty=1, sku="21232"),
            row(invoice="2", cust=1.0, country="France", qty=4, date="2010-03-20 10:00"),
            row(invoice="3", cust=1.0, country="EIRE", qty=1, sku="21232"),
        )
    )
    cp = customer_product(clean, ANCHOR)
    assert list(cp.columns) == ["customer_id", "country", "sku", "first_week", "qty", "n_orders"]
    hearts = cp.loc[cp["sku"] == "85123A"].iloc[0]
    assert (hearts["country"], hearts["qty"], hearts["n_orders"]) == ("France", 6, 2)
    assert hearts["first_week"] == "2010-W09"
    assert set(cp["country"]) == {"France"}  # one country per customer: most frequent


def test_price_bands_quantiles_ties_share_band() -> None:
    prices = pd.Series(
        [0.5, 1.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 100.0], index=list("abcdefghij")
    )
    bands = price_bands(prices, 5)
    assert bands.min() == 1 and bands.max() == 5
    assert bands["b"] == bands["c"]
    assert bands.is_monotonic_increasing
    shuffled = price_bands(prices.iloc[::-1], 5)
    assert shuffled.reindex(prices.index).equals(bands)


def test_products_schema() -> None:
    clean = clean_transactions(
        raw_rows(
            row(sku="11111", price=1.0, qty=10, date="2010-02-02 15:30"),
            row(sku="11111", price=2.0, qty=1, date="2010-01-05 08:00"),
            row(sku="22222", price=9.0),
        )
    )
    p = products(clean, 5, band_weeks=2, curve_weeks=8, week_anchor=ANCHOR)
    assert list(p.columns) == PRODUCT_COLUMNS
    assert PRODUCT_COLUMNS == [
        "sku", "description", "price_band", "first_sale", "launch_price", "curve_complete",
    ]  # fmt: skip
    first = p.set_index("sku")
    assert first.loc["11111", "first_sale"] == pd.Timestamp("2010-01-05")
    # 2010-01-05 (W01) and 2010-02-02 (W05) are its first two selling weeks
    assert first.loc["11111", "launch_price"] == 1.0
    assert set(p["price_band"]) <= set(range(1, 6))


def launch_raw(late_price: float) -> pd.DataFrame:
    """Five SKUs; each sells in ISO weeks 2010-W01, W03 (a gap) and W05. Only the W05 price
    (the third selling week) depends on `late_price`."""
    rows = []
    for i, sku in enumerate(["11111", "22222", "33333", "44444", "55555"]):
        base = float(i + 1)
        rows += [
            row(invoice=f"1{i}", sku=sku, qty=3, price=base, date="2010-01-05 10:00"),
            row(invoice=f"2{i}", sku=sku, qty=1, price=base * 10, date="2010-01-19 10:00"),
            row(
                invoice=f"3{i}",
                sku=sku,
                qty=50,
                price=late_price * (5 - i),
                date="2010-02-02 10:00",
            ),
        ]
    return raw_rows(*rows)


def test_launch_window_is_first_selling_weeks_not_calendar_weeks() -> None:
    clean = clean_transactions(launch_raw(1.0), PATTERN)
    w = launch_window(clean, 2, ANCHOR)
    # W01 and W03 are the first two selling weeks (W02 had no sales); W05 is outside
    assert sorted(w["invoice_date"].dt.normalize().unique()) == [
        pd.Timestamp("2010-01-05"), pd.Timestamp("2010-01-19"),
    ]  # fmt: skip
    with pytest.raises(ValueError, match=">= 1"):
        launch_window(clean, 0, ANCHOR)


def test_price_band_ignores_prices_after_launch_window() -> None:
    """Leakage rule L-c: prices after the first 2 selling weeks never change band or price."""
    base = products(clean_transactions(launch_raw(1.0), PATTERN), 5, 2, 8, ANCHOR)
    later = products(clean_transactions(launch_raw(1000.0), PATTERN), 5, 2, 8, ANCHOR)
    pd.testing.assert_frame_equal(base, later)
    # launch price = qty-weighted median of {base x 3, 10 * base x 1} = base
    assert base["launch_price"].tolist() == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert base["price_band"].tolist() == [1, 2, 3, 4, 5]
    # the third selling week dominates by qty: with a whole-period median the bands would flip
    leaky = products(clean_transactions(launch_raw(1.0), PATTERN), 5, 3, 8, ANCHOR)
    assert leaky["price_band"].tolist() == [5, 4, 3, 2, 1]


def test_curve_complete_is_first_sale_plus_curve_weeks() -> None:
    clean = clean_transactions(
        raw_rows(
            row(sku="11111", date="2010-01-05 08:00"),
            row(sku="11111", date="2010-06-01 08:00"),
            row(sku="22222", date="2011-02-27 23:59"),
        ),
        PATTERN,
    )
    p = products(clean, 5, 2, curve_weeks=8, week_anchor=ANCHOR).set_index("sku")
    assert p.loc["11111", "curve_complete"] == pd.Timestamp("2010-03-02")
    assert p.loc["22222", "curve_complete"] == pd.Timestamp("2011-04-24")
    days = (p["curve_complete"] - p["first_sale"]).dt.days
    assert days.tolist() == [56, 56]
    p3 = products(clean, 5, 2, curve_weeks=3, week_anchor=ANCHOR).set_index("sku")
    assert p3.loc["11111", "curve_complete"] == pd.Timestamp("2010-01-26")


# ---------------------------------------------------------------- scopes


def weekly_frame(spec: dict[str, list[int]]) -> pd.DataFrame:
    rows = []
    for sku, qtys in spec.items():
        for i, q in enumerate(qtys):
            rows.append(
                {
                    "sku": sku,
                    "week_start": datetime(2010, 1, 4) + timedelta(weeks=i),
                    "qty": q,
                    "revenue": float(q),
                }
            )
    return pd.DataFrame(rows)


FAR_FUTURE = datetime(2100, 1, 4)


def test_forecast_set_filters_history_then_ranks_by_revenue() -> None:
    weekly = weekly_frame({"a": [1, 1, 1], "b": [9, 9, 0], "c": [100, 0, 0], "d": [5, 5, 5]})
    fs = forecast_set(weekly, top_n=2, min_weeks=2, before=FAR_FUTURE)
    assert fs["sku"].tolist() == ["b", "d"]  # c has too few selling weeks; a is ranked third
    assert fs["rank"].tolist() == [1, 2]
    assert fs["weeks_with_sales"].tolist() == [2, 3]


def test_forecast_set_uses_only_weeks_before_cutoff() -> None:
    # weeks start Mon 2010-01-04; cutoff = week index 3 (Mon 2010-01-25)
    weekly = weekly_frame(
        {
            "steady": [5, 5, 5, 0, 0, 0],  # qualifies before the cutoff, revenue 15
            "late": [0, 0, 1, 9, 9, 9],  # 1 selling week before the cutoff: only qualifies after
            "boom": [4, 4, 4, 900, 900, 900],  # post-cutoff revenue must not lift its rank
        }
    )
    cutoff = datetime(2010, 1, 25)
    fs = forecast_set(weekly, top_n=2, min_weeks=2, before=cutoff)
    assert fs["sku"].tolist() == ["steady", "boom"]
    assert fs["revenue"].tolist() == [15.0, 12.0]
    assert fs["weeks_with_sales"].tolist() == [3, 3]
    # without the cutoff "late" would qualify and "boom" would rank first
    leaky = forecast_set(weekly, top_n=3, min_weeks=2, before=FAR_FUTURE)
    assert leaky["sku"].tolist() == ["boom", "late", "steady"]


def test_iso_week_monday() -> None:
    assert iso_week_monday("2011-W30") == datetime(2011, 7, 25)
    assert iso_week_monday("2009-W53") == datetime(2009, 12, 28)
    assert iso_week_monday("2010-W01") == datetime(2010, 1, 4)
    with pytest.raises(ValueError, match="ISO week"):
        iso_week_monday("2011-30")


def scope_cfg(**overrides: object) -> ScopeCfg:
    return CFG.scope.model_copy(update=overrides)


def test_launch_set_thresholds_and_split() -> None:
    scope = scope_cfg(
        launch_min_weeks_after_start=16,
        launch_min_weeks_after_launch=8,
        validation_launch_from="2010-04-01",
        validation_launch_to="2010-12-31",
        test_launch_from="2011-01-01",
        test_launch_to="2011-09-30",
    )
    start, end = datetime(2009, 12, 1, 7, 45), datetime(2011, 12, 9, 12, 50)
    # data starts in week of Mon 2009-11-30; 16 weeks later is Mon 2010-03-22
    prods = pd.DataFrame(
        {
            "sku": ["old", "edge_start", "val", "test", "late_ok", "too_late"],
            "first_sale": pd.to_datetime(
                ["2010-03-21", "2010-03-22", "2010-12-31", "2011-01-01", "2011-10-10", "2011-10-17"]
            ),
        }
    )
    ls = launch_set(prods, start, end, scope, ANCHOR).set_index("sku")
    # last week starts Mon 2011-12-05: 8 weeks after 2011-10-10, 7 after 2011-10-17
    assert sorted(ls.index) == ["edge_start", "late_ok", "test", "val"]
    assert ls.loc["edge_start", "weeks_after_start"] == 16
    assert ls.loc["late_ok", "weeks_after_launch"] == 8
    assert ls["split"].to_dict() == {
        "edge_start": "none", "late_ok": "none", "test": "test", "val": "validation",
    }  # fmt: skip
    marked = mark_launches(prods, ls.reset_index())
    assert marked["is_launch"].tolist() == [False, True, True, True, True, False]


# ---------------------------------------------------------------- raw file and pipeline


def test_download_raw_verifies_existing_file_without_fetching(tmp_path: Path) -> None:
    f = tmp_path / "raw.xlsx"
    f.write_bytes(b"hello")

    def no_fetch(url: str, dest: Path) -> None:
        raise AssertionError("must not download when the file exists")

    sha = sha256_file(f)
    assert (
        download_raw(tmp_path, filename="raw.xlsx", url="x", expected_sha256=sha, fetch=no_fetch)
        == f
    )
    with pytest.raises(ChecksumError):
        download_raw(
            tmp_path, filename="raw.xlsx", url="x", expected_sha256="0" * 64, fetch=no_fetch
        )
    assert f.read_bytes() == b"hello"  # never modified


def test_download_raw_fetches_and_unzips_when_missing(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("online_retail_II.xlsx", b"payload")
    calls: list[str] = []

    def fake_fetch(url: str, dest: Path) -> None:
        calls.append(url)
        dest.write_bytes(buf.getvalue())

    dest = tmp_path / "raw"
    out = download_raw(
        dest,
        filename="online_retail_II.xlsx",
        url="https://example/x.zip",
        expected_sha256="",
        fetch=fake_fetch,
    )
    assert out.read_bytes() == b"payload"
    assert calls == ["https://example/x.zip"]
    assert sorted(p.name for p in dest.iterdir()) == ["online_retail_II.xlsx"]


def test_read_raw_reads_every_sheet(tmp_path: Path) -> None:
    path = tmp_path / "two_sheets.xlsx"
    a = raw_rows(row(invoice="1"))
    b = raw_rows(row(invoice="C2", sku="21232"))
    with pd.ExcelWriter(path) as xw:
        a.to_excel(xw, sheet_name="Year 2009-2010", index=False)
        b.to_excel(xw, sheet_name="Year 2010-2011", index=False)
    raw = read_raw(path)
    assert raw["Invoice"].tolist() == ["1", "C2"]
    assert raw["StockCode"].tolist() == ["85123A", "21232"]
    assert raw.attrs["sheet_rows"] == {"Year 2009-2010": 1, "Year 2010-2011": 1}


def tmp_cfg(tmp_path: Path, raw_sha256: str = "") -> ProjectConfig:
    paths = CFG.paths.model_copy(
        update={
            "raw_dir": tmp_path / "raw",
            "processed_dir": tmp_path / "proc",
            "data_readme": tmp_path / "README.md",
        }
    )
    data = CFG.data.model_copy(update={"raw_sha256": raw_sha256})
    return CFG.model_copy(update={"paths": paths, "data": data})


def test_build_tables_outputs() -> None:
    tables, stats = build_tables(sample_raw(), CFG)
    assert set(tables) == set(OUTPUTS)
    assert stats["rows"]["raw"] == 7
    assert stats["rows"]["rule7_no_exact_duplicates"] == 6
    assert sum(stats["price_band_counts"].values()) == stats["products"]
    assert stats["products"] == 2 and stats["customers"] == 1
    assert tables["products"]["is_launch"].dtype == np.dtype(bool)


def test_run_ingest_skips_when_outputs_exist(tmp_path: Path) -> None:
    cfg = tmp_cfg(tmp_path)
    proc = cfg.paths.processed_dir
    proc.mkdir(parents=True)
    for name in [*OUTPUTS]:
        (proc / f"{name}.parquet").write_bytes(b"")
    (proc / "provenance.json").write_text("{}")
    assert outputs_exist(proc)
    assert run_ingest(cfg) is None  # raw dir is empty: would fail if it tried to run


def test_run_ingest_force_writes_parquet_provenance_and_readme(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    raw_file = raw_dir / CFG.data.raw_file
    with pd.ExcelWriter(raw_file) as xw:
        sample_raw().to_excel(xw, sheet_name="Year 2009-2010", index=False)
        raw_rows(row(invoice="600001", sku="21232", date="2011-02-01 10:00")).to_excel(
            xw, sheet_name="Year 2010-2011", index=False
        )
    cfg = tmp_cfg(tmp_path, raw_sha256=sha256_file(raw_file))
    readme = cfg.paths.data_readme
    readme.write_text(f"# data\n\n{README_START}\nold table\n{README_END}\n\nfooter\n")
    before = raw_file.read_bytes()

    record = run_ingest(cfg, force=True)
    assert record is not None
    proc = cfg.paths.processed_dir
    for name in OUTPUTS:
        assert len(pd.read_parquet(proc / f"{name}.parquet").columns) > 0
    assert json.loads((proc / "provenance.json").read_text()) == record
    assert record["rows"]["raw"] == 8
    assert record["sheet_rows"] == {"Year 2009-2010": 7, "Year 2010-2011": 1}
    assert record["forecast_set_before"] == iso_week_monday(CFG.cycles.first).date().isoformat()
    text = readme.read_text()
    assert provenance_markdown(record) in text and "old table" not in text
    assert text.endswith("footer\n")
    assert raw_file.read_bytes() == before  # raw input untouched
    assert run_ingest(cfg) is None  # second run skips


def test_committed_readme_matches_provenance() -> None:
    prov = CFG.paths.processed_dir / "provenance.json"
    if not prov.exists():
        pytest.skip("no processed data yet (run `make data`)")
    record = json.loads(prov.read_text())
    text = CFG.paths.data_readme.read_text()
    block = text[text.index(README_START) + len(README_START) : text.index(README_END)]
    assert block.strip() == provenance_markdown(record).strip()
