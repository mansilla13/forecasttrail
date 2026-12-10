"""Forecasts for new products with no sales history, from similar past products (analogs).

Open `method.py` first; `step.py` writes the cold-start forecasts into the graph.

WP6 - Cold-start forecasts from analog products (hybrid vector + graph).

Rules: tune weights on validation launches only; report on test launches only.
Leakage rules (docs/plan.md): L-b, an analog is eligible only if its whole 8-week curve was known
at the new product's launch (`curve_complete <= launch`, which implies first_sale < launch);
L-a, week-1 customer scoring counts only BOUGHT edges with `first_week` < the launch week, for
shared customers and for the analog's customer total. Both are enforced in queries/analog/ and
tested in tests/test_analog.py. Method, tuning and evaluation: `forecasttrail.analog.method`.
"""

from __future__ import annotations

import numpy as np

from forecasttrail.analog.method import (
    GraphReader,
    Launch,
    Mode,
    cold_start_curve,
    find_analogs,
)
from forecasttrail.config import get_config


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


__all__ = [
    "GraphReader",
    "Launch",
    "Mode",
    "cold_start_curve",
    "embed_descriptions",
    "find_analogs",
]
