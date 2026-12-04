"""WP6 - Cold-start forecasts from analog products (hybrid vector + graph).

Rules: tune weights on validation launches only; report on test launches only;
every analog candidate has first_sale < the new product's launch date (leakage test).
"""

from __future__ import annotations

from typing import Literal

import numpy as np
import pandas as pd
import relate

from forecasttrail.config import get_config

Mode = Literal["day0", "week1"]


def embed_descriptions(descriptions: list[str]) -> np.ndarray:
    """fastembed with settings.embeddings.model; returns float32 array (n, dims).

    Model weights are cached under paths.fastembed_cache (downloaded once). Implemented in WP2,
    which writes the vectors to Product.desc_emb.
    """
    from fastembed import TextEmbedding  # noqa: PLC0415 - heavy import, only when embedding

    cfg = get_config()
    model = TextEmbedding(model_name=cfg.embeddings.model, cache_dir=str(cfg.paths.fastembed_cache))
    vectors = list(model.embed(descriptions, batch_size=cfg.build.embed_batch_size))
    out = np.asarray(vectors, dtype=np.float32).reshape(len(descriptions), -1)
    if out.shape[1] != cfg.embeddings.dimensions:
        raise ValueError(
            f"{cfg.embeddings.model} returned {out.shape[1]}-d vectors, "
            f"settings.embeddings.dimensions is {cfg.embeddings.dimensions}"
        )
    return out


def find_analogs(conn: relate.Connection, sku: str, mode: Mode, k: int) -> pd.DataFrame:
    """Run queries/analog/<mode>.cypher; columns: sku, score, and evidence columns."""
    raise NotImplementedError("WP6")


def cold_start_curve(analogs: pd.DataFrame, sales: pd.DataFrame, weeks: int) -> pd.DataFrame:
    """Similarity-weighted shape x level over the first `weeks` weeks after launch."""
    raise NotImplementedError("WP6")
