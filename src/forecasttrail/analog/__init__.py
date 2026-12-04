"""WP6 - Cold-start forecasts from analog products (hybrid vector + graph).

Rules: tune weights on validation launches only; report on test launches only;
every analog candidate has first_sale < the new product's launch date (leakage test).
"""

from __future__ import annotations

from typing import Literal

import numpy as np
import pandas as pd
import relate

Mode = Literal["day0", "week1"]


def embed_descriptions(descriptions: list[str]) -> np.ndarray:
    """fastembed with settings.embeddings.model; returns float32 array (n, dims)."""
    raise NotImplementedError("WP6 (embeddings are written in WP2)")


def find_analogs(conn: relate.Connection, sku: str, mode: Mode, k: int) -> pd.DataFrame:
    """Run queries/analog/<mode>.cypher; columns: sku, score, and evidence columns."""
    raise NotImplementedError("WP6")


def cold_start_curve(analogs: pd.DataFrame, sales: pd.DataFrame, weeks: int) -> pd.DataFrame:
    """Similarity-weighted shape x level over the first `weeks` weeks after launch."""
    raise NotImplementedError("WP6")
