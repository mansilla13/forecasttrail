"""Cleaning rules 1-7 and aggregations for Online Retail II (design doc "Data", ADR-0004).

Every function here is pure: it never mutates its input and does no I/O.
Rule 7 (drop exact duplicate rows) runs first, on the rows in source layout, so every later
count is net of duplicates and "exact" means the values as published (before any trimming or
upper-casing). Rules 1-5 then work on transaction rows after `standardize_columns`; rule 6 is
`weekly_sales`.
"""

from __future__ import annotations

from datetime import datetime
from typing import cast

import numpy as np
import pandas as pd
from pandas.tseries.frequencies import to_offset

from forecasttrail.config import DataCfg, get_config

# Source column -> internal column. The raw xlsx headers are the keys.
RAW_COLUMNS = {
    "Invoice": "invoice",
    "StockCode": "sku",
    "Description": "description",
    "Quantity": "qty",
    "InvoiceDate": "invoice_date",
    "Price": "price",
    "Customer ID": "customer_id",
    "Country": "country",
}

CLEAN_COLUMNS = list(RAW_COLUMNS.values())
PRODUCT_COLUMNS = [
    "sku", "description", "price_band", "first_sale", "launch_price", "curve_complete",
]  # fmt: skip
RULE_STEPS = (
    "rule7_no_exact_duplicates",
    "rule1_no_cancellations",
    "rule2_real_products",
    "rule3_positive_qty_price",
    "rule4_one_description",
    "rule5_customer_optional",
)


def _data_cfg() -> DataCfg:
    return get_config().data


def standardize_columns(raw: pd.DataFrame) -> pd.DataFrame:
    """Rename the source headers and fix dtypes. Drops no rows."""
    df = raw.loc[:, list(RAW_COLUMNS)].rename(columns=RAW_COLUMNS)
    return pd.DataFrame(
        {
            "invoice": df["invoice"].astype("string").str.strip(),
            "sku": df["sku"].astype("string").str.strip(),
            "description": df["description"].astype("string"),
            "qty": df["qty"].astype("int64"),
            "invoice_date": pd.to_datetime(df["invoice_date"]),
            "price": df["price"].astype("float64"),
            "customer_id": df["customer_id"],
            "country": df["country"].astype("string").str.strip(),
        },
        index=df.index,
    )


# ---------------------------------------------------------------- rule 7, rules 1-5


def drop_exact_duplicates(raw: pd.DataFrame) -> pd.DataFrame:
    """Rule 7: drop exact duplicate rows (all source columns equal), keeping the first.

    Works on the source layout (`RAW_COLUMNS` keys) and runs before every other rule, so
    rows that only become equal after trimming or upper-casing are not duplicates. ADR-0004.
    """
    return raw.loc[~raw.duplicated(subset=list(RAW_COLUMNS), keep="first")].copy()


def drop_cancellations(df: pd.DataFrame) -> pd.DataFrame:
    """Rule 1: drop cancellations (invoice number starting with "C")."""
    return df.loc[~df["invoice"].str.upper().str.startswith("C").fillna(False)].copy()


def keep_real_products(df: pd.DataFrame, stockcode_pattern: str) -> pd.DataFrame:
    """Rule 2: keep stock codes matching the product pattern.

    Codes are upper-cased first: the source mixes cases for the same product
    (`72349b` and `72349B`), and the pattern only allows upper-case suffixes.
    """
    out = df.copy()
    out["sku"] = out["sku"].str.upper()
    keep = out["sku"].str.fullmatch(stockcode_pattern).fillna(False).astype(bool)
    return out.loc[keep]


def drop_non_positive(df: pd.DataFrame) -> pd.DataFrame:
    """Rule 3: drop rows with quantity <= 0 or price <= 0."""
    return df.loc[(df["qty"] > 0) & (df["price"] > 0)].copy()


def one_description_per_sku(df: pd.DataFrame) -> pd.DataFrame:
    """Rule 4: each SKU gets its most frequent description, upper-cased and trimmed.

    Frequency counts rows after normalization; ties go to the alphabetically first text.
    Missing descriptions are ignored when voting and replaced by the SKU's winner.
    """
    out = df.copy()
    norm = out["description"].str.strip().str.upper().replace("", pd.NA)
    votes = (
        pd.DataFrame({"sku": out["sku"], "description": norm})
        .dropna()
        .value_counts()
        .rename("n")
        .reset_index()
        .sort_values(["sku", "n", "description"], ascending=[True, False, True])
        .drop_duplicates("sku")
    )
    winner = cast(pd.Series, votes.set_index("sku")["description"])
    out["description"] = cast(pd.Series, out["sku"]).map(winner).astype("string")
    return out


def normalize_customer(df: pd.DataFrame) -> pd.DataFrame:
    """Rule 5: keep rows without a customer (they count toward sales).

    The customer id becomes a nullable string ("13085"); rows where it is missing are
    excluded later by `customer_product` only.
    """
    out = df.copy()
    ids = pd.Series(pd.to_numeric(out["customer_id"], errors="coerce"), index=out.index)
    ids = ids.astype("Int64")
    out["customer_id"] = ids.astype("string")
    return out


def clean_with_counts(raw: pd.DataFrame, stockcode_pattern: str) -> tuple[pd.DataFrame, dict]:
    """Apply rule 7, then rules 1-5, in that order; also return the row count after each rule
    (keys `raw` and `RULE_STEPS`, in application order)."""
    counts: dict[str, int] = {"raw": len(raw)}
    df = drop_exact_duplicates(raw)
    counts["rule7_no_exact_duplicates"] = len(df)
    df = standardize_columns(df)
    df = drop_cancellations(df)
    counts["rule1_no_cancellations"] = len(df)
    df = keep_real_products(df, stockcode_pattern)
    counts["rule2_real_products"] = len(df)
    df = drop_non_positive(df)
    counts["rule3_positive_qty_price"] = len(df)
    df = one_description_per_sku(df)
    counts["rule4_one_description"] = len(df)
    df = normalize_customer(df)
    counts["rule5_customer_optional"] = len(df)
    df = df.sort_values(["invoice_date", "invoice", "sku"], kind="stable").reset_index(drop=True)
    return cast(pd.DataFrame, df[CLEAN_COLUMNS]), counts


def clean_transactions(raw: pd.DataFrame, stockcode_pattern: str | None = None) -> pd.DataFrame:
    """Apply cleaning rule 7, then rules 1-5. Pure function: same input, same output."""
    if stockcode_pattern is None:
        stockcode_pattern = _data_cfg().stockcode_pattern
    return clean_with_counts(raw, stockcode_pattern)[0]


# ---------------------------------------------------------------- weeks and prices


def week_start(dates: pd.Series, week_anchor: str | None = None) -> pd.Series:
    """Start date (midnight) of the week containing each timestamp.

    `week_anchor` is a pandas weekly frequency; its weekday is the first day of the week.
    Rule 6 asks for ISO weeks, so the anchor must be Monday.
    """
    week_anchor = week_anchor or _data_cfg().week_anchor
    weekday = getattr(to_offset(week_anchor), "weekday", None)
    if weekday != 0:
        raise ValueError(f"week_anchor must anchor Monday (ISO weeks), got {week_anchor!r}")
    day = pd.to_datetime(dates).dt.normalize()
    return day - pd.to_timedelta(day.dt.weekday, unit="D")


def iso_week_monday(week_id: str) -> datetime:
    """Monday (midnight) of an ISO week id such as `2011-W30`."""
    year, sep, week = week_id.partition("-W")
    if not sep or not year.isdigit() or not week.isdigit():
        raise ValueError(f"not an ISO week id like '2011-W30': {week_id!r}")
    return datetime.fromisocalendar(int(year), int(week), 1)


def iso_week_label(starts: pd.Series) -> pd.Series:
    """`2011-W30` style ISO week labels."""
    iso = pd.to_datetime(starts).dt.isocalendar()
    return (iso["year"].astype(str) + "-W" + iso["week"].astype(str).str.zfill(2)).astype("string")


def weighted_median(df: pd.DataFrame, keys: list[str], value: str, weight: str) -> pd.Series:
    """Weighted (lower) median of `value` per group: first value whose cumulative weight
    reaches half of the group total. Returns a Series indexed by `keys`."""
    g = df.groupby([*keys, value])[weight].sum().reset_index()
    g = g.sort_values([*keys, value], kind="stable")
    cum = g.groupby(keys)[weight].cumsum()
    total = g.groupby(keys)[weight].transform("sum")
    hit = g.loc[cum * 2 >= total]
    return cast(pd.Series, hit.drop_duplicates(keys).set_index(keys)[value])


def weekly_sales(clean: pd.DataFrame, week_anchor: str | None = None) -> pd.DataFrame:
    """Columns: sku, week_iso, week_start, qty, revenue, price (rule 6).

    One row per SKU and week from the SKU's first sale week to the last week in the data
    (weeks without sales have qty 0 and revenue 0). Weekly price is the quantity-weighted
    median unit price, forward-filled in weeks without sales.
    """
    week_anchor = week_anchor or _data_cfg().week_anchor
    df = clean.assign(
        week_start=week_start(cast(pd.Series, clean["invoice_date"]), week_anchor),
        revenue=clean["qty"] * clean["price"],
    )
    sold = pd.DataFrame(
        df.groupby(["sku", "week_start"], as_index=False).agg(
            qty=("qty", "sum"), revenue=("revenue", "sum")
        )
    )
    sold["price"] = sold.set_index(["sku", "week_start"]).index.map(
        weighted_median(df, ["sku", "week_start"], "price", "qty")
    )

    weeks = pd.date_range(df["week_start"].min(), df["week_start"].max(), freq=week_anchor)
    first = pd.DataFrame(sold.groupby("sku", as_index=False).agg(first_week=("week_start", "min")))
    grid = first.merge(pd.DataFrame({"week_start": weeks}), how="cross")
    grid = grid.loc[grid["week_start"] >= grid["first_week"], ["sku", "week_start"]]

    out = grid.merge(sold, on=["sku", "week_start"], how="left")
    out = out.sort_values(["sku", "week_start"], kind="stable").reset_index(drop=True)
    out["qty"] = out["qty"].fillna(0).astype("int64")
    out["revenue"] = out["revenue"].fillna(0.0).astype("float64")
    out["price"] = out.groupby("sku")["price"].ffill().astype("float64")
    out["week_iso"] = iso_week_label(out["week_start"])
    out["sku"] = out["sku"].astype("string")
    return cast(pd.DataFrame, out[["sku", "week_iso", "week_start", "qty", "revenue", "price"]])


# ---------------------------------------------------------------- products and customers


def customer_product(clean: pd.DataFrame, week_anchor: str | None = None) -> pd.DataFrame:
    """Columns: customer_id, country, sku, first_week, qty, n_orders.

    Rule 5: rows without a customer id are left out. A customer's country is the most
    frequent one on their rows (ties: alphabetical). `first_week` is the ISO week label of
    the customer's first purchase of the SKU.
    """
    df = clean.loc[clean["customer_id"].notna()]
    country = (
        df.groupby(["customer_id", "country"])
        .size()
        .rename("n")
        .reset_index()
        .sort_values(["customer_id", "n", "country"], ascending=[True, False, True])
        .drop_duplicates("customer_id")
        .set_index("customer_id")["country"]
    )
    out = pd.DataFrame(
        df.groupby(["customer_id", "sku"], as_index=False).agg(
            first_date=("invoice_date", "min"), qty=("qty", "sum"), n_orders=("invoice", "nunique")
        )
    )
    out["first_week"] = iso_week_label(week_start(cast(pd.Series, out["first_date"]), week_anchor))
    out["country"] = out["customer_id"].map(country).astype("string")
    out["qty"] = out["qty"].astype("int64")
    out["n_orders"] = out["n_orders"].astype("int64")
    out = out.sort_values(["customer_id", "sku"], kind="stable").reset_index(drop=True)
    return cast(
        pd.DataFrame, out[["customer_id", "country", "sku", "first_week", "qty", "n_orders"]]
    )


def price_bands(prices: pd.Series, n_bands: int) -> pd.Series:
    """Band 1..n_bands of each price, cut at the (n_bands - 1) inner quantiles of `prices`.

    A price equal to a cut point goes to the lower band, so equal prices always share a band
    and the result does not depend on row order.
    """
    edges = np.quantile(prices.to_numpy(dtype="float64"), np.arange(1, n_bands) / n_bands)
    band = np.searchsorted(edges, prices.to_numpy(dtype="float64"), side="left") + 1
    return pd.Series(band.astype("int64"), index=prices.index, name="price_band")


def launch_window(
    clean: pd.DataFrame, n_weeks: int, week_anchor: str | None = None
) -> pd.DataFrame:
    """Clean rows that fall in each SKU's first `n_weeks` weeks with sales (its launch window).

    Weeks are ISO weeks (rule 6); a week counts when the SKU has a clean row in it (every clean
    row has qty > 0). Data after the window never changes the result (leakage rule L-c).
    """
    if n_weeks < 1:
        raise ValueError(f"price_band_weeks must be >= 1, got {n_weeks}")
    weeks = week_start(cast(pd.Series, clean["invoice_date"]), week_anchor)
    rank = weeks.groupby(clean["sku"]).rank(method="dense")
    return clean.loc[rank <= n_weeks]


def products(
    clean: pd.DataFrame,
    n_bands: int | None = None,
    band_weeks: int | None = None,
    curve_weeks: int | None = None,
    week_anchor: str | None = None,
) -> pd.DataFrame:
    """Columns: sku, description, price_band (1-5), first_sale, launch_price, curve_complete.

    Everything here is known at launch or at a fixed date after it (leakage rules L-b, L-c):
    - `launch_price`: quantity-weighted median unit price over the SKU's first `band_weeks`
      weeks with sales (settings.data.price_band_weeks; see `launch_window`).
    - `price_band`: `launch_price` cut into `n_bands` bands (settings.data.price_bands) at the
      quantiles of all SKUs' launch prices.
    - `first_sale`: (midnight) date of the SKU's first clean sale.
    - `curve_complete`: `first_sale` + `curve_weeks` weeks (settings.analog.curve_weeks), the
      date on which the SKU's whole launch curve is known.
    """
    cfg = get_config()
    n_bands = n_bands if n_bands is not None else cfg.data.price_bands
    band_weeks = band_weeks if band_weeks is not None else cfg.data.price_band_weeks
    curve_weeks = curve_weeks if curve_weeks is not None else cfg.analog.curve_weeks
    out = pd.DataFrame(
        clean.groupby("sku", as_index=False).agg(
            description=("description", "first"), first_sale=("invoice_date", "min")
        )
    )
    out["first_sale"] = out["first_sale"].dt.normalize()
    out["curve_complete"] = out["first_sale"] + np.timedelta64(7 * curve_weeks, "D")
    window = launch_window(clean, band_weeks, week_anchor)
    med = weighted_median(window, ["sku"], "price", "qty")
    out["launch_price"] = cast(pd.Series, out["sku"]).map(med).astype("float64")
    out["price_band"] = cast(pd.Series, out["sku"]).map(price_bands(med, n_bands)).astype("int64")
    out["sku"] = out["sku"].astype("string")
    out = out.sort_values("sku", kind="stable").reset_index(drop=True)
    return cast(pd.DataFrame, out[PRODUCT_COLUMNS])
