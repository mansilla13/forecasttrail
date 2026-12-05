"""pytest plugin (Track A, WP3): a small real-data store and settings for forecast tests.

`forecast_inputs` = the WP2 fixture slice (tests/conftest.py `fixture_frames`) reduced to the
graph tables the cycles need (products, themes, HAS_THEME, weeks, SOLD), a small forecast set
chosen with the real forecast-set rule (pre-cycle cutoff), and settings with a smaller model.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass

import pandas as pd
import pytest
import relate

from forecasttrail.config import ProjectConfig, get_config, get_themes
from forecasttrail.forecast.cycles import split_weekly
from forecasttrail.graph import RetryStats, apply_schema, open_store
from forecasttrail.graph.build import (
    BaseFrames,
    _records,
    load_rows,
    product_rows,
    sold_rows,
    theme_matches,
    theme_rows,
    week_rows,
)
from forecasttrail.ingest.clean import iso_week_monday
from forecasttrail.ingest.scopes import forecast_set

N_SKUS = 12
MIN_WEEKS = 40  # the slice is small; the real rule uses settings.scope.forecast_min_weeks
N_CYCLES = 3
N_ESTIMATORS = 40


@dataclass(frozen=True)
class ForecastInputs:
    sales: pd.DataFrame
    prices: pd.DataFrame
    skus: list[str]
    cfg: ProjectConfig
    frames: BaseFrames


def small_cfg() -> ProjectConfig:
    cfg = get_config()
    return cfg.model_copy(
        update={
            "cycles": cfg.cycles.model_copy(update={"count": N_CYCLES}),
            "model": cfg.model.model_copy(update={"n_estimators": N_ESTIMATORS}),
        }
    )


def load_graph(conn: relate.Connection, frames: BaseFrames, batch_size: int) -> None:
    """The base-graph tables the cycles read (no customers, no embeddings)."""
    stats = RetryStats()
    themes = get_themes()
    tables = [
        ("load/products", product_rows(frames)),
        ("load/themes", theme_rows(themes)),
        ("load/has_theme", _records(theme_matches(frames.products, themes))),
        ("load/weeks", week_rows(frames)),
        ("load/sold", sold_rows(frames)),
    ]
    for query, rows in tables:
        load_rows(conn, query, rows, batch_size=batch_size, stats=stats)


@pytest.fixture(scope="session")
def forecast_inputs(fixture_frames: BaseFrames) -> ForecastInputs:
    cfg = small_cfg()
    sales, prices = split_weekly(fixture_frames.weekly_sales)
    cutoff = iso_week_monday(cfg.cycles.first)
    fset = forecast_set(fixture_frames.weekly_sales, N_SKUS, MIN_WEEKS, before=cutoff)
    return ForecastInputs(sales, prices, sorted(fset["sku"].astype(str)), cfg, fixture_frames)


@pytest.fixture
def forecast_store(
    forecast_inputs: ForecastInputs,
) -> Iterator[Callable[[BaseFrames | None], relate.Connection]]:
    """Factory: a fresh in-memory store with the base tables of `frames` (default: the slice)."""
    opened: list[relate.Connection] = []

    def make(frames: BaseFrames | None = None) -> relate.Connection:
        conn = open_store()
        apply_schema(conn, dims=3)
        load_graph(conn, frames or forecast_inputs.frames, forecast_inputs.cfg.build.batch_size)
        opened.append(conn)
        return conn

    yield make
    for conn in opened:
        conn.close()
