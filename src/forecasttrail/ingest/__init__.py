"""WP1 - Download, clean and aggregate Online Retail II (UCI id 502, CC BY 4.0).

Cleaning rules (each must have its own unit test, see design doc "Data"):
1. Drop cancellations: Invoice starting with "C".
2. Keep real products only: StockCode matching settings.data.stockcode_pattern.
3. Drop Quantity <= 0 or Price <= 0.
4. One description per SKU: most frequent, upper-cased, trimmed.
5. Missing Customer ID counts toward sales but not toward the customer graph.
6. Weekly ISO aggregation (Monday start); weekly price = qty-weighted median, forward-filled.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd


def download_raw(dest_dir: Path) -> Path:
    """Fetch the raw xlsx (or via ucimlrepo), verify SHA-256, return its path."""
    raise NotImplementedError("WP1")


def clean_transactions(raw: pd.DataFrame) -> pd.DataFrame:
    """Apply cleaning rules 1-5. Pure function: same input, same output."""
    raise NotImplementedError("WP1")


def weekly_sales(clean: pd.DataFrame) -> pd.DataFrame:
    """Columns: sku, week_iso, week_start, qty, revenue, price (rule 6)."""
    raise NotImplementedError("WP1")


def customer_product(clean: pd.DataFrame) -> pd.DataFrame:
    """Columns: customer_id, country, sku, first_week, qty, n_orders."""
    raise NotImplementedError("WP1")


def products(clean: pd.DataFrame) -> pd.DataFrame:
    """Columns: sku, description, price_band (1-5), first_sale (date)."""
    raise NotImplementedError("WP1")
