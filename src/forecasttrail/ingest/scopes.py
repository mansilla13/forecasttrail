"""Scopes (design doc "Data" > "Scopes"): forecast set, launch set, validation/test launches.

Pure functions over the outputs of `weekly_sales` and `products`; thresholds come from
settings.scope and are passed in.
"""

from __future__ import annotations

from datetime import datetime
from typing import cast

import pandas as pd

from forecasttrail.config import ScopeCfg
from forecasttrail.ingest.clean import week_start

VALIDATION = "validation"
TEST = "test"
NO_SPLIT = "none"


def forecast_set(
    weekly: pd.DataFrame, top_n: int, min_weeks: int, before: datetime
) -> pd.DataFrame:
    """Top `top_n` SKUs by revenue among those with >= `min_weeks` weeks of sales.

    Only weeks with `week_start < before` count, for both the revenue ranking and the
    selling-week threshold, so the selection never looks at the planning cycles
    (`before` = Monday of settings.cycles.first). A week counts as sales history when the SKU
    sold (qty > 0) in it.
    Columns: sku, revenue, weeks_with_sales, rank (1 = highest revenue; ties by sku);
    revenue and weeks_with_sales are pre-cutoff values.
    """
    hist = weekly.loc[weekly["week_start"] < pd.Timestamp(before)]
    g = pd.DataFrame(
        hist.groupby("sku", as_index=False).agg(
            revenue=("revenue", "sum"), weeks_with_sales=("qty", lambda q: int((q > 0).sum()))
        )
    )
    g = g.loc[g["weeks_with_sales"] >= min_weeks]
    g = g.sort_values(["revenue", "sku"], ascending=[False, True], kind="stable").head(top_n)
    g = g.reset_index(drop=True)
    g["rank"] = pd.Series(range(1, len(g) + 1), dtype="int64")
    g["weeks_with_sales"] = g["weeks_with_sales"].astype("int64")
    return cast(pd.DataFrame, g[["sku", "revenue", "weeks_with_sales", "rank"]])


def launch_set(
    products: pd.DataFrame,
    data_start: datetime,
    data_end: datetime,
    scope: ScopeCfg,
    week_anchor: str | None = None,
) -> pd.DataFrame:
    """Products launched inside the data window, with their validation/test split.

    In the launch set when, counting in whole weeks between week starts:
    - launch week >= `launch_min_weeks_after_start` weeks after the first data week, and
    - last data week >= `launch_min_weeks_after_launch` weeks after the launch week.
    `split` is "validation" / "test" when `first_sale` falls in the configured date window
    (inclusive), else "none".
    Columns: sku, first_sale, launch_week, weeks_after_start, weeks_after_launch, split.
    """
    start_w = week_start(pd.Series([data_start]), week_anchor).iloc[0]
    end_w = week_start(pd.Series([data_end]), week_anchor).iloc[0]
    launch_w = week_start(cast(pd.Series, products["first_sale"]), week_anchor)
    out = pd.DataFrame(
        {
            "sku": products["sku"],
            "first_sale": products["first_sale"],
            "launch_week": launch_w,
            "weeks_after_start": ((launch_w - start_w).dt.days // 7).astype("int64"),
            "weeks_after_launch": ((end_w - launch_w).dt.days // 7).astype("int64"),
        }
    )
    keep = (out["weeks_after_start"] >= scope.launch_min_weeks_after_start) & (
        out["weeks_after_launch"] >= scope.launch_min_weeks_after_launch
    )
    out = out.loc[keep].copy()
    day = out["first_sale"].dt.normalize()
    val = day.between(
        pd.Timestamp(scope.validation_launch_from), pd.Timestamp(scope.validation_launch_to)
    )
    test = day.between(pd.Timestamp(scope.test_launch_from), pd.Timestamp(scope.test_launch_to))
    out["split"] = NO_SPLIT
    out.loc[val, "split"] = VALIDATION
    out.loc[test, "split"] = TEST
    out["split"] = out["split"].astype("string")
    return out.sort_values("sku", kind="stable").reset_index(drop=True)


def mark_launches(products: pd.DataFrame, launches: pd.DataFrame) -> pd.DataFrame:
    """Return `products` with a bool `is_launch` column (sku in the launch set)."""
    return products.assign(is_launch=products["sku"].isin(launches["sku"]).astype(bool))
