"""SIMULATED planning events: late data fixes, price changes, a new model version, manual edits.

Planners' manual edits are called overrides. Their answers are known, so explanations and FVA
can be checked. `step.py` writes them.

WP4 - Synthetic planning events: injected changes and planner personas (pure functions).

Everything here is SIMULATED and labeled as such in the graph (Change.injected = true,
Override.simulated = true, Planner.persona starting "simulated:"), in data/ground_truth/ and in
every description ("Simulated: ..."). Seeded via settings.simulation.seed. Decisions: ADR-0008.

- `plan_changes`: the change plan of every cycle (data_revision, price_change, model_bump).
- `apply_changes`: sales and prices as known at a cycle, with the changes booked up to it.
- `model_for_cycle`: the model settings of a cycle (bumped from the model_bump cycle on).
- `persona_overrides`: the three planner personas' overrides of one cycle's forecasts.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

import numpy as np
import pandas as pd

from forecasttrail.config import ModelCfg, SimulationCfg

ChangeKind = Literal["data_revision", "price_change", "model_bump"]

CHANGE_COLUMNS = (
    "id",
    "cycle",
    "sku",
    "kind",
    "magnitude",
    "expected_driver",
    "description",
    "weeks",  # data_revision: number of revised weeks (1-3); 0 otherwise
    "injected",  # always True: every planned change is simulated
)
OVERRIDE_COLUMNS = (
    "id",
    "planner",
    "persona",
    "cycle",
    "sku",
    "target_week",
    "horizon",
    "forecast_id",
    "delta_pct",
    "reason",
    "simulated",
)
EXPECTED_DRIVER: dict[str, str] = {
    "data_revision": "lag_1|rolling_4",  # either one counts as the expected top driver
    "price_change": "price",
    "model_bump": "OTHER",
}
SOURCE: dict[str, str] = {
    "data_revision": "sales_history",
    "price_change": "price_list",
    "model_bump": "model",
}
# Hyper-parameters a model_bump may change; the feature set (lags, windows) stays fixed so the
# Driver nodes stay the same across cycles.
BUMPABLE = frozenset(
    {"n_estimators", "learning_rate", "num_leaves", "min_child_samples", "tweedie_variance_power"}
)


def _monday(iso: str) -> date:
    year, week = iso.split("-W")
    return date.fromisocalendar(int(year), int(week), 1)


def _iso(day: date) -> str:
    y, w, _ = day.isocalendar()
    return f"{y}-W{w:02d}"


def last_known_week(cycle: str) -> date:
    """Monday of the last complete week known at the cycle's as_of (the forecast origin)."""
    return _monday(cycle) - timedelta(weeks=1)


def _cycle_rng(seed: int, cycle: str) -> np.random.Generator:
    year, week = cycle.split("-W")
    return np.random.default_rng([seed, int(year), int(week)])


# ---------------------------------------------------------------- injected changes


def no_changes() -> pd.DataFrame:
    """An empty changes frame (the columns of `plan_changes`)."""
    return pd.DataFrame({c: pd.Series(dtype="object") for c in CHANGE_COLUMNS})


def plan_changes(
    skus: list[str],
    cycles: list[str],
    sim: SimulationCfg,
    *,
    sales: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """The seeded change plan. Columns: CHANGE_COLUMNS, one row per change.

    Per cycle: `data_revisions_per_cycle` data_revision SKUs (+revision_range on the last
    revision_weeks known weeks), `price_changes_per_cycle` price_change SKUs (list price x
    (1 + one of price_deltas) from the cycle on), and one model_bump (sku "") in cycle number
    `model_bump_cycle` (1-based). SKUs are distinct within a cycle and, while the forecast set
    allows, never reused across cycles (clean ground truth). With `sales` (sku, week_start,
    qty), a data_revision only picks a SKU that sold in every revised week (else +x% of 0 would
    change nothing). Cycles are processed in order, so a cycle's picks depend only on data up to
    that cycle.
    """
    rng = np.random.default_rng(sim.seed)
    pool = sorted(set(skus))
    sold: set[tuple[str, date]] | None = None
    if sales is not None:
        pos = sales.loc[(sales["qty"] > 0) & sales["sku"].isin(pool)]
        sold = set(
            zip(
                pos["sku"].astype(str),
                [t.date() for t in pd.to_datetime(pos["week_start"])],
                strict=True,
            )
        )
    used: set[str] = set()
    rows: list[dict[str, Any]] = []
    lo_w, hi_w = sim.revision_weeks
    for number, cycle in enumerate(cycles, start=1):
        last = last_known_week(cycle)
        taken: set[str] = set()
        plan = [("data_revision", sim.data_revisions_per_cycle)]
        plan.append(("price_change", sim.price_changes_per_cycle))
        for kind, count in plan:
            for _ in range(count):
                if kind == "data_revision":
                    weeks = int(rng.integers(lo_w, hi_w + 1))
                    magnitude = round(float(rng.uniform(*sim.revision_range)), 3)
                    revised = [last - timedelta(weeks=i) for i in range(weeks)]
                else:
                    weeks = 0
                    magnitude = float(sim.price_deltas[int(rng.integers(len(sim.price_deltas)))])
                    revised = []
                ok = [
                    s
                    for s in pool
                    if s not in taken and (sold is None or all((s, d) in sold for d in revised))
                ]
                fresh = [s for s in ok if s not in used]
                candidates = fresh or ok
                if not candidates:
                    raise ValueError(f"no eligible SKU for a {kind} in cycle {cycle}")
                sku = candidates[int(rng.integers(len(candidates)))]
                taken.add(sku)
                used.add(sku)
                rows.append(_change_row(cycle, sku, kind, magnitude, weeks, revised, sim))
        if number == sim.model_bump_cycle:
            rows.append(_change_row(cycle, "", "model_bump", None, 0, [], sim))
    if not rows:
        return no_changes()
    return pd.DataFrame(rows, columns=pd.Index(CHANGE_COLUMNS))


def _change_row(  # noqa: PLR0917
    cycle: str,
    sku: str,
    kind: str,
    magnitude: float | None,
    weeks: int,
    revised: list[date],
    sim: SimulationCfg,
) -> dict[str, Any]:
    if kind == "data_revision":
        span = f"{_iso(revised[-1])}..{_iso(revised[0])}" if weeks > 1 else _iso(revised[0])
        description = (
            f"Simulated: late-booked wholesale order revises {sku} sales in {span} "
            f"(last {weeks} known week{'s' if weeks > 1 else ''}) by {magnitude:+.0%}"
        )
        cid = f"chg:{cycle}:{kind}:{sku}"
    elif kind == "price_change":
        description = f"Simulated: list price of {sku} changed by {magnitude:+.0%} from {cycle} on"
        cid = f"chg:{cycle}:{kind}:{sku}"
    else:
        params = ", ".join(f"{k}={v}" for k, v in sorted(sim.model_bump_params.items()))
        description = (
            f"Simulated: model upgrade to version {sim.model_bump_version} ({params}) for all "
            f"forecast-set SKUs from {cycle} on"
        )
        cid = f"chg:{cycle}:{kind}"
    return {
        "id": cid,
        "cycle": cycle,
        "sku": sku,
        "kind": kind,
        "magnitude": magnitude,
        "expected_driver": EXPECTED_DRIVER[kind],
        "description": description,
        "weeks": weeks,
        "injected": True,
    }


def _booked(changes: pd.DataFrame, cycle: str) -> pd.DataFrame:
    """Changes booked at `cycle` or earlier."""
    mon = _monday(cycle)
    return changes.loc[[_monday(str(c)) <= mon for c in changes["cycle"]]]


@dataclass(frozen=True)
class Revision:
    """qty x (1 + magnitude), rounded to units, on weeks first..last (Mondays, inclusive)."""

    sku: str
    first: date
    last: date
    magnitude: float


@dataclass(frozen=True)
class PriceShift:
    """price x (1 + magnitude) on every week >= start (Monday)."""

    sku: str
    start: date
    magnitude: float


def change_specs(changes: pd.DataFrame) -> tuple[list[Revision], list[PriceShift]]:
    """What each change does to the inputs. A data_revision revises the `weeks` last known weeks
    of its cycle, or, when the row has a non-empty `week` (ISO id; E3a decoys, ADR-0020/0022),
    that week only. A price_change shifts the price from its cycle's last known week on. A
    model_bump changes no data."""
    revs: list[Revision] = []
    shifts: list[PriceShift] = []
    has_week = "week" in changes.columns
    for r in changes.to_dict("records"):
        kind, sku, m = str(r["kind"]), str(r["sku"]), r["magnitude"]
        last = last_known_week(str(r["cycle"]))
        if kind == "data_revision":
            week = str(r["week"]) if has_week and isinstance(r["week"], str) else ""
            if week:
                first = last = _monday(week)
            else:
                first = last - timedelta(weeks=int(r["weeks"]) - 1)
            revs.append(Revision(sku, first, last, float(m)))
        elif kind == "price_change":
            shifts.append(PriceShift(sku, last, float(m)))
    return revs, shifts


def apply_specs(
    sales: pd.DataFrame, prices: pd.DataFrame, revs: list[Revision], shifts: list[PriceShift]
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(sales, prices) with the revisions and price shifts applied in order (inputs unchanged)."""
    if revs:
        sales = sales.copy()
        qty = sales["qty"].to_numpy(dtype=np.float64).copy()
        for r in revs:
            mask = (
                (sales["sku"] == r.sku)
                & (sales["week_start"] >= pd.Timestamp(r.first))
                & (sales["week_start"] <= pd.Timestamp(r.last))
            ).to_numpy()
            qty[mask] = np.rint(qty[mask] * (1.0 + r.magnitude))
        sales["qty"] = pd.Series(qty, index=sales.index).astype(sales["qty"].dtype)
    if shifts:
        prices = prices.copy()
        price = prices["price"].to_numpy(dtype=np.float64).copy()
        for p in shifts:
            mask = (
                (prices["sku"] == p.sku) & (prices["week_start"] >= pd.Timestamp(p.start))
            ).to_numpy()
            price[mask] = price[mask] * (1.0 + p.magnitude)
        prices["price"] = price
    return sales, prices


def apply_changes(
    sales: pd.DataFrame, prices: pd.DataFrame, changes: pd.DataFrame, cycle: str
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (sales, prices) as known at `cycle`: every change booked at `cycle` or earlier
    applied, later ones not. Inputs are never modified; an empty plan returns them unchanged.

    - data_revision booked at c: qty x (1 + magnitude), rounded to units, on the `weeks` last
      known weeks of c (L_c - weeks + 1 .. L_c); it stays in the history of later cycles.
    - price_change booked at c: price x (1 + magnitude) on every week >= L_c, so the price known
      at c's origin (and every later origin) is the new list price; earlier weeks keep theirs.
    - model_bump: no data change (see `model_for_cycle`).
    """
    if changes.empty:
        return sales, prices
    return apply_specs(sales, prices, *change_specs(_booked(changes, cycle)))


def model_for_cycle(
    model: ModelCfg, changes: pd.DataFrame, cycle: str, sim: SimulationCfg
) -> ModelCfg:
    """The model settings of `cycle`: bumped (model_bump_params, version model_bump_version)
    when a model_bump is booked at `cycle` or earlier, else unchanged."""
    if changes.empty or not (_booked(changes, cycle)["kind"] == "model_bump").any():
        return model
    bad = set(sim.model_bump_params) - BUMPABLE
    if bad:
        raise ValueError(f"model_bump_params may only change {sorted(BUMPABLE)}: {sorted(bad)}")
    update: dict[str, Any] = {**sim.model_bump_params, "version": sim.model_bump_version}
    return ModelCfg.model_validate({**model.model_dump(), **update})


def change_sources(changes: pd.DataFrame) -> list[str]:
    return [SOURCE[str(k)] for k in changes["kind"]]


# ---------------------------------------------------------------- planner personas


def informed_candidates(forecasts: pd.DataFrame, sim: SimulationCfg) -> int:
    """Forecasts qualifying for informed_planner: actual >= (1 + informed_threshold) x value."""
    qualifies = forecasts["actual"] >= (1.0 + sim.informed_threshold) * forecasts["value"]
    return int((qualifies & (forecasts["value"] > 0)).sum())


def override_fva(overrides: pd.DataFrame, forecasts: pd.DataFrame) -> pd.DataFrame:
    """FVA per planner (owner rule: a missing SOLD row = 0 units, so every override counts).

    overrides: OVERRIDE_COLUMNS; forecasts: id, value, actual. Returns planner, n, mae_model,
    mae_final, fva (= mae_model - mae_final; positive = the override helped).
    """
    m = overrides.merge(
        forecasts[["id", "value", "actual"]], left_on="forecast_id", right_on="id", how="left"
    )
    final = m["value"] * (1.0 + m["delta_pct"])
    m = m.assign(err_model=(m["value"] - m["actual"]).abs(), err_final=(final - m["actual"]).abs())
    g = m.groupby("planner", sort=True)
    out = pd.DataFrame(
        {"n": g.size(), "mae_model": g["err_model"].mean(), "mae_final": g["err_final"].mean()}
    )
    out["fva"] = out["mae_model"] - out["mae_final"]
    return out.reset_index()


@dataclass(frozen=True)
class Planner:
    name: str
    persona: str  # starts with "simulated:"
    reason: str  # Override.reason (one per persona, so FVA groups by it)


def planners(sim: SimulationCfg) -> list[Planner]:
    """The simulated planner personas: the design doc's three "Synthetic planners" plus
    informed_planner (owner decision 2026-12-05), which reads realized actuals."""
    up, rnd, frac = sim.christmas_uplift, sim.random_delta, sim.informed_fraction
    return [
        Planner(
            "christmas_booster",
            f"simulated: adds {up:+.0%} to Christmas-themed lines (expected to hurt accuracy)",
            f"Simulated: Christmas uplift {up:+.0%}",
        ),
        Planner(
            "stockout_fixer",
            "simulated: corrects SKUs with a recent stockout-like drop "
            "(design expectation: help; measured: hurts, ADR-0011)",
            "Simulated: correct a stockout-like drop",
        ),
        Planner(
            "random_tweaker",
            f"simulated: random +-{rnd:.0%} tweaks (expected neutral)",
            f"Simulated: random +-{rnd:.0%} tweak",
        ),
        Planner(
            "informed_planner",
            "simulated, informed by future outcomes; positive FVA by construction: moves "
            f"~{frac:.0%} of the way toward the realized actual where it beat the forecast by "
            f">= {sim.informed_threshold:.0%}",
            "Simulated: informed by future outcomes (positive FVA by construction)",
        ),
    ]


def christmas_lines(  # noqa: PLR0917
    sales: pd.DataFrame,
    skus: Iterable[str],
    themed: Iterable[str],
    year: int,
    season: tuple[int, int],
    ratio: float,
) -> set[str]:
    """Christmas-themed lines: SKUs with the Christmas theme, plus seasonal sellers whose mean
    weekly units in ISO weeks `season` of `year` are >= ratio x their mean over all of `year`
    (a year before the first cycle: no leakage)."""
    pool = sorted(set(skus))
    s = sales.loc[sales["sku"].isin(pool)]
    iso = s["week_start"].dt.isocalendar()
    s = s.loc[(iso["year"] == year).to_numpy()]
    wk = s["week_start"].dt.isocalendar()["week"]
    n_year = date(year, 12, 28).isocalendar()[1]
    lo, hi = season
    in_season = ((wk >= lo) & (wk <= hi)).to_numpy()
    year_mean = s.groupby("sku")["qty"].sum() / n_year
    season_mean = s.loc[in_season].groupby("sku")["qty"].sum() / (hi - lo + 1)
    r = (season_mean / year_mean.reindex(season_mean.index)).dropna()
    return (set(themed) & set(pool)) | set(r.index[r >= ratio].astype(str))


def stockout_drops(
    sales: pd.DataFrame, skus: Iterable[str], cycle: str, sim: SimulationCfg
) -> pd.Series:
    """SKU -> prior mean weekly units, for SKUs whose last known week at `cycle` sold
    <= stockout_drop_ratio x the mean of the `stockout_window` weeks before it (prior mean >=
    stockout_min_units). `sales` must be the frame as known at the cycle."""
    last = pd.Timestamp(last_known_week(cycle))
    first = last - timedelta(weeks=sim.stockout_window)
    s = sales.loc[sales["sku"].isin(sorted(set(skus)))]
    s = s.loc[(s["week_start"] >= first) & (s["week_start"] <= last)]
    prior = (
        s.loc[s["week_start"] < last].groupby("sku")["qty"].sum() / sim.stockout_window
    ).astype(float)
    now = s.loc[s["week_start"] == last].groupby("sku")["qty"].sum().reindex(prior.index)
    now = now.fillna(0.0)
    flag = (prior >= sim.stockout_min_units) & (now <= sim.stockout_drop_ratio * prior)
    out = prior.loc[flag]
    out.index = out.index.astype(str)
    return out.sort_index()


def persona_overrides(forecasts: pd.DataFrame, cycle: str, sim: SimulationCfg) -> pd.DataFrame:
    """The simulated planners' overrides of one cycle. Columns: OVERRIDE_COLUMNS.

    forecasts: the cycle's statistical forecasts with columns id, sku, cycle, target_week,
    horizon, value, christmas_line (bool), drop_prior (prior mean units, NaN unless the SKU has
    a stockout-like drop at the cycle), actual (units sold in the target week, 0 when there is no
    SOLD row; read only by informed_planner). Each planner picks up to `overrides_per_planner`
    forecasts of the cycle (seeded by seed and cycle; never one another planner already took):
    - christmas_booster: Christmas-themed lines, delta = +christmas_uplift;
    - stockout_fixer: drop SKUs, delta = stockout_correction x (prior / value - 1), capped at
      stockout_max_delta; skipped when the model already forecasts >= the prior level;
    - random_tweaker: any forecast, delta = +-random_delta;
    - informed_planner (SIMULATED private information, positive FVA by construction): forecasts
      whose actual >= (1 + informed_threshold) x value, delta = informed_fraction x
      (actual / value - 1) x lognormal(0, informed_noise).
    Planners draw in that order from one seeded stream, so adding a later planner never changes
    an earlier planner's picks.
    Override id = "ovr:<planner>:<forecast id>" (shared with track C's record_override).
    """
    rows = forecasts.loc[forecasts["cycle"] == cycle].sort_values("id", ignore_index=True)
    rng = _cycle_rng(sim.seed, cycle)
    n = sim.overrides_per_planner
    christmas, stockout, tweaker, informed = planners(sim)
    taken: set[str] = set()
    out: list[dict[str, Any]] = []

    def pick(cand: pd.DataFrame) -> pd.DataFrame:
        cand = cand.loc[~cand["id"].isin(sorted(taken))]
        if cand.empty:
            return cand
        ix = np.sort(rng.choice(len(cand), size=min(n, len(cand)), replace=False))
        chosen = cand.iloc[ix]
        taken.update(chosen["id"].tolist())
        return chosen

    def emit(planner: Planner, chosen: pd.DataFrame, deltas: Iterable[float]) -> None:
        for (_, r), d in zip(chosen.iterrows(), deltas, strict=True):
            out.append(
                {
                    "id": f"ovr:{planner.name}:{r['id']}",
                    "planner": planner.name,
                    "persona": planner.persona,
                    "cycle": cycle,
                    "sku": str(r["sku"]),
                    "target_week": str(r["target_week"]),
                    "horizon": int(r["horizon"]),
                    "forecast_id": str(r["id"]),
                    "delta_pct": round(float(d), 4),
                    "reason": planner.reason,
                    "simulated": True,
                }
            )

    chosen = pick(rows.loc[rows["christmas_line"].astype(bool)])
    emit(christmas, chosen, [sim.christmas_uplift] * len(chosen))

    gap = sim.stockout_correction * (rows["drop_prior"] / rows["value"] - 1.0)
    fix = rows.assign(delta=gap.clip(upper=sim.stockout_max_delta))
    chosen = pick(fix.loc[fix["drop_prior"].notna() & (fix["delta"] >= sim.stockout_min_delta)])
    emit(stockout, chosen, chosen["delta"].tolist())

    chosen = pick(rows)
    signs = rng.choice([-1.0, 1.0], size=len(chosen))
    emit(tweaker, chosen, (sim.random_delta * signs).tolist())

    positive = rows["value"] > 0  # the ratio is undefined for a zero forecast
    ratio = rows["actual"] / rows["value"].where(positive)
    chosen = pick(rows.loc[(positive & (ratio >= 1.0 + sim.informed_threshold)).to_numpy()])
    noise = rng.lognormal(0.0, sim.informed_noise, size=len(chosen))
    move = sim.informed_fraction * (chosen["actual"] / chosen["value"] - 1.0)
    emit(informed, chosen, (move.to_numpy() * noise).tolist())

    return pd.DataFrame(out, columns=pd.Index(OVERRIDE_COLUMNS))
