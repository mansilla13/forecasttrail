"""WP6: analog cold-start forecasts (design doc "Analog forecast construction (E4)").

Pipeline per new product (a launch):
1. Candidate pools from the graph: `analog/day0` (vector + themes + log price, whole SEARCH pool)
   and `analog/week1` (customers of the launch week). Both enforce L-b (curve_complete <= launch)
   in Cypher; week1 also enforces L-a (BOUGHT.first_week < launch week on the analog side).
2. Analog curves (`analog/curves`): weeks 1..curve_weeks since each analog's launch week, turned
   into a shape (share of the curve total) and a level (curve total).
3. Ranking in Python over the pool, with the same score as the Cypher query
   (`sim + w_theme * shared_themes - w_price * price_dist`), so tuning can re-rank one pool for
   every grid point. Day 0: top-k by that score. Week 1: top-k by
   `(1 - mix) * day0_cos / max + mix * cosine / max` over the union of both pools.
   Relate's `sim` is (1 + cos) / 2; curve weights use the raw cosine scale (`cosine_weight`).
4. Curve: similarity-weighted mean shape x weighted mean level (day 0); week 1 keeps the shape and
   rescales the level so week 1 matches the observed week-1 sales (and nothing else of the new
   product is read).
5. Tuning (`tune`) on validation launches only; it refuses any other split.

All graph reads go through `GraphReader`, which records every query, its parameters and the SKUs
it returned (the tuning-isolation test asserts on that log).
"""

from __future__ import annotations

import dataclasses
import itertools
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd
import relate

from forecasttrail.config import AnalogCfg
from forecasttrail.graph.queries import run_query_df
from forecasttrail.ingest.pipeline import output_paths
from forecasttrail.ingest.scopes import TEST, VALIDATION

Mode = Literal["day0", "week1"]
Method = Literal["analog", "theme_avg", "vector_knn"]
MODES: tuple[Mode, ...] = ("day0", "week1")
METHODS: tuple[Method, ...] = ("analog", "theme_avg", "vector_knn")
THEMES_FORCED = "analog_themes_forced"  # E4 sensitivity method name (ADR-0005, day 0 only)
SENSITIVITY_LABEL = "sensitivity (pre-committed in ADR-0005; method unchanged)"
EPS = 1e-9
ISO_WEEK = re.compile(r"\d{4}-W\d{2}")


# ---------------------------------------------------------------- calendar helpers


def as_date(x: Any) -> date:
    """A pandas/arrow date-like value as datetime.date."""
    if isinstance(x, date):  # datetime.date (and datetime) from Relate rows
        return date(x.year, x.month, x.day)
    ts = pd.Timestamp(x)
    return date(int(ts.year), int(ts.month), int(ts.day))


def week_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def iso_week_id(d: date) -> str:
    """ISO week id ('2011-W09') of a date; ids compare chronologically as strings."""
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def iso_week_plus(iso: str, n: int) -> str:
    year, week = iso.split("-W")
    return iso_week_id(date.fromisocalendar(int(year), int(week), 1) + timedelta(weeks=n))


@dataclass(frozen=True)
class Launch:
    """A new product: launch = first_sale (DATE), launch_week = its ISO week id."""

    sku: str
    launch: date
    split: str

    @property
    def launch_week(self) -> str:
        return iso_week_id(self.launch)


def read_launches(processed_dir: Path, split: str | None = None) -> list[Launch]:
    """Launches from WP1's launch_set.parquet (the split owner), sorted by sku."""
    ls = pd.read_parquet(output_paths(processed_dir)["launch_set"])
    if split is not None:
        ls = ls[ls["split"] == split]
    out = [
        Launch(str(s), as_date(d), str(sp))
        for s, d, sp in zip(ls["sku"], ls["first_sale"], ls["split"], strict=True)
    ]
    return sorted(out, key=lambda x: x.sku)


# ---------------------------------------------------------------- graph access


class GraphReader:
    """Runs named queries and records what was asked and returned (tuning isolation)."""

    def __init__(self, conn: relate.Connection) -> None:
        self.conn = conn
        self.log: list[tuple[str, dict[str, Any]]] = []
        self.returned_skus: set[str] = set()
        self._curves: dict[str, np.ndarray] = {}

    def df(self, name: str, params: dict[str, Any]) -> pd.DataFrame:
        self.log.append((name, dict(params)))
        out = run_query_df(self.conn, name, params)
        if "sku" in out.columns:
            self.returned_skus.update(out["sku"].astype(str))
        return out

    def asked_skus(self) -> set[str]:
        """Every SKU passed as $new or inside $skus."""
        out: set[str] = set()
        for _, p in self.log:
            if "new" in p:
                out.add(str(p["new"]))
            out.update(str(s) for s in p.get("skus", []))
        return out

    def curves(self, skus: Iterable[str], weeks: int) -> dict[str, np.ndarray]:
        """Weekly qty for weeks 1..`weeks` since each SKU's launch week (cached per reader)."""
        want = sorted(set(skus) - set(self._curves))
        if want:
            df = self.df("analog/curves", {"skus": want})
            self._curves.update(curve_arrays(df, want, weeks))
        return {s: self._curves[s] for s in skus}


def curve_arrays(df: pd.DataFrame, skus: Sequence[str], weeks: int) -> dict[str, np.ndarray]:
    """Long rows (sku, first_sale, week_start, qty) -> {sku: qty per week 1..weeks}, zeros filled.

    Week h covers the ISO week starting `monday(first_sale) + (h - 1) weeks`.
    """
    out = {s: np.zeros(weeks, dtype=float) for s in skus}
    for sku, first, start, qty in zip(
        df["sku"], df["first_sale"], df["week_start"], df["qty"], strict=True
    ):
        h = (as_date(start) - week_monday(as_date(first))).days // 7
        if 0 <= h < weeks:
            out[str(sku)][h] += float(qty)
    return out


def find_analogs(
    reader: GraphReader,
    launch: Launch,
    mode: Mode,
    k: int,
    *,
    w_theme: float = 0.0,
    w_price: float = 0.0,
) -> pd.DataFrame:
    """Run queries/analog/<mode>.cypher for one launch (plan §3 columns plus evidence)."""
    if mode == "day0":
        params = {
            "new": launch.sku,
            "launch": launch.launch,
            "w_theme": w_theme,
            "w_price": w_price,
            "k": k,
        }
    else:
        week: object = launch.launch_week
        if not (
            isinstance(week, str) and ISO_WEEK.fullmatch(week)
        ):  # BOUGHT.first_week is an ISO id string
            raise ValueError(
                f"launch_week must be an ISO week id string, got {launch.launch_week!r}"
            )
        params = {
            "new": launch.sku,
            "launch": launch.launch,
            "launch_week": launch.launch_week,
            "k": k,
        }
    return reader.df(f"analog/{mode}", params)


# ---------------------------------------------------------------- candidate pools


@dataclass
class Pool:
    """All candidates of one launch (union of the day-0 and week-1 pools) with their curves."""

    launch: Launch
    skus: np.ndarray  # str
    in_day0: np.ndarray  # bool
    sim: np.ndarray  # nan where not in day0
    shared_themes: np.ndarray
    price_dist: np.ndarray
    cosine: np.ndarray  # 0 where not in week1
    shapes: np.ndarray  # (n, weeks), rows sum to 1
    levels: np.ndarray  # (n,), > 0


def fetch_pool(reader: GraphReader, launch: Launch, cfg: AnalogCfg) -> Pool:
    d0 = find_analogs(reader, launch, "day0", cfg.day0_pool)
    w1 = find_analogs(reader, launch, "week1", cfg.week1_pool)
    skus = sorted(set(d0["sku"].astype(str)) | set(w1["sku"].astype(str)))
    curves = reader.curves(skus, cfg.curve_weeks)
    keep = [s for s in skus if curves[s].sum() > 0]
    d0i = d0.assign(sku=d0["sku"].astype(str)).set_index("sku")
    w1i = w1.assign(sku=w1["sku"].astype(str)).set_index("sku")
    in_day0 = np.array([s in d0i.index for s in keep], dtype=bool)

    def col(frame: pd.DataFrame, name: str, default: float) -> np.ndarray:
        return np.array(
            [float(frame.at[s, name]) if s in frame.index else default for s in keep], dtype=float
        )

    mat = np.array([curves[s] for s in keep], dtype=float).reshape(len(keep), cfg.curve_weeks)
    levels = mat.sum(axis=1)
    shapes = mat / np.where(levels > 0, levels, 1.0)[:, None]
    return Pool(
        launch=launch,
        skus=np.array(keep, dtype=object),
        in_day0=in_day0,
        sim=col(d0i, "sim", np.nan),
        shared_themes=col(d0i, "shared_themes", 0.0),
        price_dist=col(d0i, "price_dist", 0.0),
        cosine=col(w1i, "cosine", 0.0),
        shapes=shapes,
        levels=levels,
    )


# ---------------------------------------------------------------- ranking and curves


@dataclass(frozen=True)
class AnalogParams:
    w_theme: float
    w_price: float
    k: int  # day-0 analogs
    mix: float  # week-1 score: (1 - mix) * day0 + mix * customer
    k_week1: int
    k_vector: int  # vector-only kNN baseline
    shrink: float = 1.0  # week-1 level: 1 = match week 1 exactly, 0 = keep the day-0 level


def _top(skus: np.ndarray, score: np.ndarray, mask: np.ndarray, k: int) -> np.ndarray:
    """Indices of the k best rows within mask, by score desc then sku asc (= Cypher ORDER BY)."""
    idx = np.flatnonzero(mask)
    if idx.size == 0:
        return idx
    order = np.lexsort((skus[idx].astype(str), -score[idx]))
    return idx[order[:k]]


def _weights(score: np.ndarray) -> np.ndarray:
    """Non-negative scores normalized to sum 1 (uniform if all are 0)."""
    w = np.clip(score, 0.0, None)
    total = w.sum()
    return w / total if total > EPS else np.full(len(score), 1.0 / max(len(score), 1))


def cosine_weight(score: np.ndarray) -> np.ndarray:
    """Relate's cosine SEARCH score is (1 + cos) / 2 in [0, 1] (orthogonal = 0.5). Curve weights
    use the raw cosine 2 * score - 1, clipped at 0: orthogonal analogs weigh 0, identical ones 1.
    Applied to the day-0 score it gives cos + 2 * w_theme * shared - 2 * w_price * price_dist."""
    return np.clip(2.0 * np.asarray(score, dtype=float) - 1.0, 0.0, None)


def day0_score(pool: Pool, w_theme: float, w_price: float) -> np.ndarray:
    return pool.sim + w_theme * pool.shared_themes - w_price * pool.price_dist


def rank(
    pool: Pool, params: AnalogParams, method: Literal["day0", "week1", "vector"]
) -> tuple[np.ndarray, np.ndarray]:
    """(row indices, normalized weights) of the analogs a method uses for this pool."""
    if method == "vector":
        score = np.nan_to_num(pool.sim, nan=-np.inf)
        idx = _top(pool.skus, score, pool.in_day0, params.k_vector)
        return idx, _weights(cosine_weight(pool.sim[idx]))
    d = day0_score(pool, params.w_theme, params.w_price)
    if method == "day0":
        idx = _top(pool.skus, np.nan_to_num(d, nan=-np.inf), pool.in_day0, params.k)
        return idx, _weights(cosine_weight(d[idx]))
    d = np.nan_to_num(cosine_weight(d), nan=0.0)  # not in the day-0 pool -> 0
    d_norm = d / d.max() if d.size and d.max() > EPS else d
    c_norm = (
        pool.cosine / pool.cosine.max()
        if pool.cosine.size and pool.cosine.max() > 0
        else (pool.cosine)
    )
    combined = (1.0 - params.mix) * d_norm + params.mix * c_norm
    idx = _top(pool.skus, combined, np.ones(len(pool.skus), dtype=bool), params.k_week1)
    return idx, _weights(combined[idx])


def cold_start_curve(
    shapes: np.ndarray,
    levels: np.ndarray,
    weights: np.ndarray,
    week1_obs: float | None = None,
    shrink: float = 1.0,
) -> np.ndarray:
    """Weighted mean shape x weighted mean level (day 0).

    With `week1_obs` (week 1): the level that makes the curve's week 1 equal the observed week-1
    sales, L1 = week1_obs / shape[0], is blended with the day-0 level L0 on the log1p scale:
    level = expm1((1 - shrink) * log1p(L0) + shrink * log1p(L1)). shrink = 1 is the design doc's
    exact rescaling; smaller values damp the blow-up when the mean shape has little week-1 mass
    (launch late in its ISO week). Falls back to L0 if shape[0] is 0. Empty analog set -> zeros.
    """
    weeks = shapes.shape[1] if shapes.ndim == 2 else 0
    if len(weights) == 0:
        return np.zeros(weeks)
    w = weights / weights.sum()
    shape = w @ shapes
    level = float(w @ levels)
    if week1_obs is not None and shape[0] > EPS:
        implied = week1_obs / shape[0]
        level = float(np.expm1((1.0 - shrink) * np.log1p(level) + shrink * np.log1p(implied)))
    return level * shape


def pool_curve(
    pool: Pool,
    params: AnalogParams,
    method: Literal["day0", "week1", "vector"],
    week1_obs: float | None,
) -> np.ndarray:
    idx, w = rank(pool, params, method)
    return cold_start_curve(pool.shapes[idx], pool.levels[idx], w, week1_obs, params.shrink)


@dataclass
class ThemePool:
    """Theme-average baseline: eligible products (curve_complete <= launch) with themes/curves."""

    skus: np.ndarray
    curve_complete: np.ndarray  # datetime64[D]
    themes: list[frozenset[str]]
    shapes: np.ndarray
    levels: np.ndarray


def fetch_theme_pool(reader: GraphReader, until: date, weeks: int) -> ThemePool:
    """Every product eligible for a launch on `until`, its themes and its curve."""
    df = reader.df("analog/eligible", {"launch": until})
    skus = df["sku"].astype(str).tolist()
    curves = reader.curves(skus, weeks)
    keep = [i for i, s in enumerate(skus) if curves[s].sum() > 0]
    mat = np.array([curves[skus[i]] for i in keep], dtype=float).reshape(len(keep), weeks)
    levels = mat.sum(axis=1)
    return ThemePool(
        skus=np.array([skus[i] for i in keep], dtype=object),
        curve_complete=np.array(
            [as_date(df["curve_complete"].iloc[i]) for i in keep], dtype="datetime64[D]"
        ),
        themes=[frozenset(df["themes"].iloc[i]) for i in keep],
        shapes=mat / np.where(levels > 0, levels, 1.0)[:, None],
        levels=levels,
    )


def theme_curve(
    tp: ThemePool,
    launch: date,
    themes: frozenset[str],
    week1_obs: float | None,
    shrink: float = 1.0,
) -> np.ndarray:
    """Equal-weight mean shape x mean level over eligible products sharing >= 1 theme with the
    new product (all eligible products if it has no theme or none share one)."""
    eligible = tp.curve_complete <= np.datetime64(launch, "D")
    share = np.array([bool(t & themes) for t in tp.themes], dtype=bool) & eligible
    mask = share if share.any() else eligible
    idx = np.flatnonzero(mask)
    return cold_start_curve(tp.shapes[idx], tp.levels[idx], np.ones(len(idx)), week1_obs, shrink)


# ---------------------------------------------------------------- metrics


def eval_weeks(mode: Mode, weeks: int) -> slice:
    """Weeks a mode is scored on: day 0 all weeks; week 1 weeks 2.. (week 1 is observed)."""
    return slice(0, weeks) if mode == "day0" else slice(1, weeks)


def pooled_wape(forecasts: np.ndarray, actuals: np.ndarray) -> float:
    denom = float(np.abs(actuals).sum())
    return float(np.abs(forecasts - actuals).sum() / denom) if denom > 0 else float("nan")


# ---------------------------------------------------------------- tuning (validation only)


@dataclass
class Tuned:
    params: AnalogParams
    n_launches: int
    ratio_q: dict[Mode, np.ndarray]  # (2, weeks): p10, p90 multipliers of actual/forecast
    grid: pd.DataFrame = field(repr=False)


def interval_multipliers(
    forecasts: np.ndarray, actuals: np.ndarray, quantiles: tuple[float, float] = (0.1, 0.9)
) -> np.ndarray:
    """Per-week empirical quantiles of actual / forecast (rows with forecast > 0)."""
    weeks = forecasts.shape[1]
    out = np.ones((2, weeks))
    for h in range(weeks):
        ok = forecasts[:, h] > EPS
        if ok.any():
            out[:, h] = np.quantile(actuals[ok, h] / forecasts[ok, h], quantiles)
    return out


def forced_theme_weight(cfg: AnalogCfg) -> float:
    """Smallest nonzero value of grid_w_theme (the "themes forced on" weight, ADR-0005)."""
    nonzero = [w for w in cfg.grid_w_theme if w > 0]
    if not nonzero:
        raise ValueError("grid_w_theme has no nonzero value")
    return float(min(nonzero))


def themes_forced_params(params: AnalogParams, cfg: AnalogCfg) -> AnalogParams:
    """The tuned params with only w_theme replaced (no retuning; `params` is not modified)."""
    return dataclasses.replace(params, w_theme=forced_theme_weight(cfg))


def tune(reader: GraphReader, launches: Sequence[Launch], cfg: AnalogCfg) -> Tuned:
    """Grid search on validation launches only (raises on any other split).

    Day 0: (w_theme, w_price, k) by pooled WAPE over weeks 1..8. Week 1: (mix, k_week1, shrink)
    with the day-0 weights, by pooled WAPE over weeks 2..8. Vector-only baseline: k (its week-1
    variant and the theme baseline's reuse the tuned shrink). Ties keep the first
    grid point. The new products' curves are read only to score (and week 1 for rescaling).
    """
    bad = sorted({lc.split for lc in launches if lc.split != VALIDATION})
    if bad:
        raise ValueError(f"tune() accepts validation launches only, got splits {bad}")
    if not launches:
        raise ValueError("tune() needs at least one validation launch")
    weeks = cfg.curve_weeks
    pools = [fetch_pool(reader, lc, cfg) for lc in launches]
    actual = np.array([reader.curves([lc.sku], weeks)[lc.sku] for lc in launches])
    week1 = actual[:, 0]
    rows: list[dict[str, Any]] = []

    def score(params: AnalogParams, method: Literal["day0", "week1", "vector"]) -> float:
        mode: Mode = "week1" if method == "week1" else "day0"
        obs = week1 if mode == "week1" else [None] * len(pools)
        fc = np.array([pool_curve(p, params, method, o) for p, o in zip(pools, obs, strict=True)])
        sl = eval_weeks(mode, weeks)
        return pooled_wape(fc[:, sl], actual[:, sl])

    base = AnalogParams(cfg.w_theme, cfg.w_price, cfg.k, 0.0, cfg.k, cfg.k)
    best_d0: tuple[float, AnalogParams] | None = None
    for wt, wp, k in itertools.product(cfg.grid_w_theme, cfg.grid_w_price, cfg.grid_k):
        p = AnalogParams(wt, wp, k, base.mix, base.k_week1, base.k_vector)
        s = score(p, "day0")
        rows.append({"stage": "day0", "w_theme": wt, "w_price": wp, "k": k, "wape": s})
        if best_d0 is None or s < best_d0[0]:
            best_d0 = (s, p)
    assert best_d0 is not None
    d0 = best_d0[1]
    best_w1: tuple[float, AnalogParams] | None = None
    for mix, k, sh in itertools.product(cfg.grid_mix, cfg.grid_k, cfg.grid_shrink):
        p = AnalogParams(d0.w_theme, d0.w_price, d0.k, mix, k, base.k_vector, sh)
        s = score(p, "week1")
        rows.append({"stage": "week1", "mix": mix, "k": k, "shrink": sh, "wape": s})
        if best_w1 is None or s < best_w1[0]:
            best_w1 = (s, p)
    assert best_w1 is not None
    best_v: tuple[float, int] | None = None
    for k in cfg.grid_k:
        s = score(AnalogParams(0.0, 0.0, k, 0.0, k, k), "vector")
        rows.append({"stage": "vector_knn", "k": k, "wape": s})
        if best_v is None or s < best_v[0]:
            best_v = (s, k)
    assert best_v is not None
    w1 = best_w1[1]
    params = AnalogParams(w1.w_theme, w1.w_price, w1.k, w1.mix, w1.k_week1, best_v[1], w1.shrink)
    ratio_q: dict[Mode, np.ndarray] = {}
    for mode in MODES:
        method: Literal["day0", "week1"] = mode
        obs = week1 if mode == "week1" else [None] * len(pools)
        fc = np.array([pool_curve(p, params, method, o) for p, o in zip(pools, obs, strict=True)])
        ratio_q[mode] = interval_multipliers(fc, actual)
    grid = pd.DataFrame(rows)
    chosen = {
        "day0": (d0.w_theme, d0.w_price, d0.k),
        "week1": (w1.mix, w1.k_week1, w1.shrink),
        "vector_knn": (best_v[1],),
    }
    grid["selected"] = [
        (r["stage"] == "day0" and (r["w_theme"], r["w_price"], r["k"]) == chosen["day0"])
        or (r["stage"] == "week1" and (r["mix"], r["k"], r["shrink"]) == chosen["week1"])
        or (r["stage"] == "vector_knn" and (r["k"],) == chosen["vector_knn"])
        for r in rows
    ]
    return Tuned(params=params, n_launches=len(launches), ratio_q=ratio_q, grid=grid)


# ---------------------------------------------------------------- evaluation (test launches)


def evaluate(
    reader: GraphReader,
    launches: Sequence[Launch],
    tuned: Tuned,
    cfg: AnalogCfg,
    sensitivity: AnalogParams | None = None,
) -> pd.DataFrame:
    """Long frame: sku, mode, method, horizon, forecast, actual, p10, p90 (p10/p90 analog only).

    With `sensitivity`, day-0 rows of method THEMES_FORCED are added: the day-0 analog curve with
    those params on the same pools (no p10/p90). The other rows do not depend on it."""
    weeks = cfg.curve_weeks
    if not launches:
        return pd.DataFrame(
            columns=pd.Index(
                ["sku", "mode", "method", "horizon", "forecast", "actual", "p10", "p90"]
            )
        )
    tp = fetch_theme_pool(reader, max(lc.launch for lc in launches), weeks)
    meta = reader.df("analog/products", {"skus": [lc.sku for lc in launches]})
    themes = {str(s): frozenset(t) for s, t in zip(meta["sku"], meta["themes"], strict=True)}
    rows: list[dict[str, Any]] = []
    for lc in launches:
        pool = fetch_pool(reader, lc, cfg)
        actual = reader.curves([lc.sku], weeks)[lc.sku]  # scoring only
        for mode in MODES:
            obs = float(actual[0]) if mode == "week1" else None  # week 1 only
            curves: dict[str, np.ndarray] = {
                "analog": pool_curve(pool, tuned.params, mode, obs),
                "theme_avg": theme_curve(
                    tp, lc.launch, themes.get(lc.sku, frozenset()), obs, tuned.params.shrink
                ),
                "vector_knn": pool_curve(pool, tuned.params, "vector", obs),
            }
            if sensitivity is not None and mode == "day0":
                curves[THEMES_FORCED] = pool_curve(pool, sensitivity, "day0", None)
            q = tuned.ratio_q[mode]
            for method, fc in curves.items():
                for h in range(weeks):
                    is_analog = method == "analog"
                    rows.append(
                        {
                            "sku": lc.sku,
                            "mode": mode,
                            "method": method,
                            "horizon": h + 1,
                            "forecast": float(fc[h]),
                            "actual": float(actual[h]),
                            "p10": float(fc[h] * q[0, h]) if is_analog else np.nan,
                            "p90": float(fc[h] * q[1, h]) if is_analog else np.nan,
                        }
                    )
    return pd.DataFrame(rows)


def bootstrap_draws(n: int, cfg: AnalogCfg) -> np.ndarray:
    """Seeded launch resamples (bootstrap_resamples x n indices), shared by every E4 table."""
    rng = np.random.default_rng(cfg.bootstrap_seed)
    return rng.integers(0, n, size=(cfg.bootstrap_resamples, n))


def bootstrap_table(long: pd.DataFrame, cfg: AnalogCfg) -> pd.DataFrame:
    """E4 table: per mode and method, pooled WAPE on the weekly curve (scored weeks: day 0 weeks
    1-8, week 1 weeks 2-8), error on the 8-week total (sum |F - A| / sum A over launches) and
    WAPE on weeks 2-8 for both modes (day 0 vs week 1 on the same weeks), each with a percentile
    bootstrap CI over
    launches; baselines also get the paired difference (baseline - analog) with its CI.
    Resamples are seeded and shared by every method and mode (paired)."""
    weeks = cfg.curve_weeks
    skus = sorted(long["sku"].unique())
    n = len(skus)
    draws = bootstrap_draws(n, cfg)
    alpha = (1.0 - cfg.ci_level) / 2.0
    rows: list[dict[str, Any]] = []
    for mode in MODES:
        sl = eval_weeks(mode, weeks)
        parts: dict[str, dict[str, np.ndarray]] = {}
        for method in METHODS:
            sub = long[(long["mode"] == mode) & (long["method"] == method)]
            f = sub.pivot(index="sku", columns="horizon", values="forecast").loc[skus].to_numpy()
            a = sub.pivot(index="sku", columns="horizon", values="actual").loc[skus].to_numpy()
            parts[method] = {
                "curve_err": np.abs(f[:, sl] - a[:, sl]).sum(axis=1),
                "curve_act": np.abs(a[:, sl]).sum(axis=1),
                "w28_err": np.abs(f[:, 1:] - a[:, 1:]).sum(axis=1),
                "w28_act": np.abs(a[:, 1:]).sum(axis=1),
                "tot_err": np.abs(f.sum(axis=1) - a.sum(axis=1)),
                "tot_act": a.sum(axis=1),
                "inside": ((a >= sub.pivot(index="sku", columns="horizon", values="p10")
                            .loc[skus].to_numpy()) & (a <= sub.pivot(index="sku", columns="horizon",
                            values="p90").loc[skus].to_numpy()))[:, sl],
            }  # fmt: skip

        def ratio(
            m: str,
            num: str,
            den: str,
            idx: np.ndarray | None = None,
            parts: dict[str, dict[str, np.ndarray]] = parts,
        ) -> np.ndarray:
            x, y = parts[m][num], parts[m][den]
            if idx is None:
                return np.array(x.sum() / y.sum())
            return x[idx].sum(axis=1) / y[idx].sum(axis=1)

        for method in METHODS:
            row: dict[str, Any] = {
                "split": TEST,
                "mode": mode,
                "method": method,
                "scored_weeks": f"{sl.start + 1}-{sl.stop}",
                "n_launches": n,
            }
            for metric, num, den in (("wape", "curve_err", "curve_act"),
                                     ("total_err", "tot_err", "tot_act"),
                                     ("wape_w2_8", "w28_err", "w28_act")):  # fmt: skip
                boot = ratio(method, num, den, draws)
                row[metric] = float(ratio(method, num, den))
                row[f"{metric}_lo"] = float(np.quantile(boot, alpha))
                row[f"{metric}_hi"] = float(np.quantile(boot, 1 - alpha))
                if method != "analog":
                    diff = boot - ratio("analog", num, den, draws)
                    row[f"{metric}_minus_analog"] = row[metric] - float(ratio("analog", num, den))
                    row[f"{metric}_minus_analog_lo"] = float(np.quantile(diff, alpha))
                    row[f"{metric}_minus_analog_hi"] = float(np.quantile(diff, 1 - alpha))
            row["p10_p90_coverage"] = (
                float(parts[method]["inside"].mean()) if method == "analog" else np.nan
            )
            rows.append(row)
    return pd.DataFrame(rows)


def sensitivity_table(long: pd.DataFrame, cfg: AnalogCfg, w_theme_forced: float) -> pd.DataFrame:
    """E4 "themes forced on" row (pre-committed in ADR-0005): day-0 WAPE (weeks 1..curve_weeks)
    and 8-week total error of THEMES_FORCED with percentile CIs, and the paired differences
    (this row - reference) against the full method (`_minus_analog`) and vector-only kNN
    (`_minus_vector_knn`), on the same resample draws as `bootstrap_table`."""
    mode: Mode = "day0"
    sl = eval_weeks(mode, cfg.curve_weeks)
    skus = sorted(long["sku"].unique())
    n = len(skus)
    draws = bootstrap_draws(n, cfg)
    alpha = (1.0 - cfg.ci_level) / 2.0
    parts: dict[str, dict[str, np.ndarray]] = {}
    for method in (THEMES_FORCED, "analog", "vector_knn"):
        sub = long[(long["mode"] == mode) & (long["method"] == method)]
        f = sub.pivot(index="sku", columns="horizon", values="forecast").loc[skus].to_numpy()
        a = sub.pivot(index="sku", columns="horizon", values="actual").loc[skus].to_numpy()
        parts[method] = {
            "curve_err": np.abs(f[:, sl] - a[:, sl]).sum(axis=1),
            "curve_act": np.abs(a[:, sl]).sum(axis=1),
            "tot_err": np.abs(f.sum(axis=1) - a.sum(axis=1)),
            "tot_act": a.sum(axis=1),
        }

    def point(m: str, num: str, den: str) -> float:
        return float(parts[m][num].sum() / parts[m][den].sum())

    def boot(m: str, num: str, den: str) -> np.ndarray:
        return parts[m][num][draws].sum(axis=1) / parts[m][den][draws].sum(axis=1)

    row: dict[str, Any] = {
        "split": TEST,
        "mode": mode,
        "method": THEMES_FORCED,
        "label": SENSITIVITY_LABEL,
        "scored_weeks": f"{sl.start + 1}-{sl.stop}",
        "n_launches": n,
        "w_theme_forced": w_theme_forced,
    }
    metrics = (("wape", "curve_err", "curve_act"), ("total_err", "tot_err", "tot_act"))
    for metric, num, den in metrics:
        b = boot(THEMES_FORCED, num, den)
        row[metric] = point(THEMES_FORCED, num, den)
        row[f"{metric}_lo"] = float(np.quantile(b, alpha))
        row[f"{metric}_hi"] = float(np.quantile(b, 1 - alpha))
        for ref in ("analog", "vector_knn"):
            diff = b - boot(ref, num, den)
            row[f"{metric}_minus_{ref}"] = row[metric] - point(ref, num, den)
            row[f"{metric}_minus_{ref}_lo"] = float(np.quantile(diff, alpha))
            row[f"{metric}_minus_{ref}_hi"] = float(np.quantile(diff, 1 - alpha))
    return pd.DataFrame([row])


def forecast_rows(
    reader: GraphReader,
    launches: Sequence[Launch],
    tuned: Tuned,
    cfg: AnalogCfg,
    mode: Mode = "day0",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Graph rows for cold-start Forecasts (plan §3 contract) and their BASED_ON edges.

    Day-0 forecasts need nothing of the new product but its launch date; id =
    sku:launch_week:target_week, horizon 1 = launch week.
    """
    if mode != "day0":
        raise ValueError("cold-start Forecast nodes are day-0 forecasts (cycle = launch week)")
    weeks = cfg.curve_weeks
    forecasts: list[dict[str, Any]] = []
    based_on: list[dict[str, Any]] = []
    q = tuned.ratio_q[mode]
    for lc in launches:
        pool = fetch_pool(reader, lc, cfg)
        idx, w = rank(pool, tuned.params, mode)
        fc = cold_start_curve(pool.shapes[idx], pool.levels[idx], w)
        cycle = lc.launch_week
        for h in range(weeks):
            target = iso_week_plus(cycle, h)
            fid = f"{lc.sku}:{cycle}:{target}"
            forecasts.append(
                {
                    "id": fid,
                    "sku": lc.sku,
                    "cycle": cycle,
                    "target_week": target,
                    "horizon": h + 1,
                    "value": round(float(fc[h]), 6),
                    "p10": round(float(fc[h] * q[0, h]), 6),
                    "p90": round(float(fc[h] * q[1, h]), 6),
                }
            )
            for r, (i, wi) in enumerate(zip(idx, w, strict=True), start=1):
                if r > cfg.graph_based_on_top:
                    break
                based_on.append(
                    {
                        "id": fid,
                        "analog": str(pool.skus[i]),
                        "weight": round(float(wi), 6),
                        "method": mode,
                        "rank": r,
                    }
                )
    return forecasts, based_on


def launches_by_sku(launches: Iterable[Launch]) -> Mapping[str, Launch]:
    return {lc.sku: lc for lc in launches}
