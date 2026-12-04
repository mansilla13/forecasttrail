"""WP1 - Download, clean and aggregate Online Retail II (UCI id 502, CC BY 4.0).

Cleaning rules (each has its own unit test, see design doc "Data"; code in `clean.py`):
1. Drop cancellations: Invoice starting with "C".
2. Keep real products only: StockCode matching settings.data.stockcode_pattern.
3. Drop Quantity <= 0 or Price <= 0.
4. One description per SKU: most frequent, upper-cased, trimmed.
5. Missing Customer ID counts toward sales but not toward the customer graph.
6. Weekly ISO aggregation (Monday start); weekly price = qty-weighted median, forward-filled.

Scopes (forecast set, launch set with validation/test split, is_launch) are in `scopes.py`;
`pipeline.py` is the I/O layer behind `ft data`.
"""

from __future__ import annotations

from forecasttrail.ingest.clean import (
    clean_transactions,
    customer_product,
    products,
    weekly_sales,
)
from forecasttrail.ingest.raw import download_raw
from forecasttrail.ingest.scopes import forecast_set, launch_set, mark_launches

__all__ = [
    "clean_transactions",
    "customer_product",
    "download_raw",
    "forecast_set",
    "launch_set",
    "mark_launches",
    "products",
    "weekly_sales",
]
