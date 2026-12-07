"""Seeded bootstrap helpers for the WP5 experiments (pure numpy).

Units (SKUs, changes, overrides) are resampled with replacement, never weeks (design doc
"Statistical care"). A resample is a row of counts: unit i drawn w[b, i] times, so any statistic
that is a ratio of per-unit sums is `(w @ num) / (w @ den)` for all resamples at once.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Ci:
    value: float
    lo: float
    hi: float


def resample_counts(n_units: int, resamples: int, seed: int) -> np.ndarray:
    """(resamples, n_units) counts of a nonparametric bootstrap over units (seeded)."""
    if n_units == 0:
        return np.zeros((resamples, 0))
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, n_units, size=(resamples, n_units))
    out = np.zeros((resamples, n_units))
    rows = np.repeat(np.arange(resamples), n_units)
    np.add.at(out, (rows, draws.ravel()), 1.0)
    return out


def _interval(samples: np.ndarray, level: float) -> tuple[float, float]:
    samples = samples[np.isfinite(samples)]
    if samples.size == 0:
        return float("nan"), float("nan")
    a = (1.0 - level) / 2.0
    lo, hi = np.quantile(samples, [a, 1.0 - a])
    return float(lo), float(hi)


def ratio_ci(num: np.ndarray, den: np.ndarray, counts: np.ndarray, level: float) -> Ci:
    """sum(num) / sum(den) with a percentile CI over the resampled units."""
    num, den = np.asarray(num, dtype=float), np.asarray(den, dtype=float)
    value = float(num.sum() / den.sum()) if den.sum() else float("nan")
    with np.errstate(divide="ignore", invalid="ignore"):
        samples = (counts @ num) / (counts @ den)
    return Ci(value, *_interval(samples, level))


def mean_ci(values: np.ndarray, counts: np.ndarray, level: float) -> Ci:
    """Mean over units with a percentile CI (counts from `resample_counts(len(values), ...)`)."""
    values = np.asarray(values, dtype=float)
    return ratio_ci(values, np.ones_like(values), counts, level)


def diff_ratio_ci(  # noqa: PLR0917
    num_a: np.ndarray,
    den_a: np.ndarray,
    num_b: np.ndarray,
    den_b: np.ndarray,
    counts: np.ndarray,
    level: float,
) -> Ci:
    """Paired difference of two ratios over the same units: a - b, same resamples for both."""
    num_a, den_a = np.asarray(num_a, dtype=float), np.asarray(den_a, dtype=float)
    num_b, den_b = np.asarray(num_b, dtype=float), np.asarray(den_b, dtype=float)
    value = float(num_a.sum() / den_a.sum() - num_b.sum() / den_b.sum())
    with np.errstate(divide="ignore", invalid="ignore"):
        samples = (counts @ num_a) / (counts @ den_a) - (counts @ num_b) / (counts @ den_b)
    return Ci(value, *_interval(samples, level))
