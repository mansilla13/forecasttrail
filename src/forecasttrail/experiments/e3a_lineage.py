"""E3a second arm (ADR-0022): week-level change lineage (`explain/change_lineage`).

Pure helpers used by `experiments.e3a`; the source-level arm (`explain/change`) and its outputs
(e3a.csv, e3a_cases.csv, e3a_decoys.csv) are untouched (gate G0). Writes, through e3a:
- e3a_lineage.csv: both arms on the same pairs, the paired difference (new - old) with a paired
  bootstrap CI (the same unit resamples for both arms), the gates G2/G3, the criteria S1/S2, the
  read-week diagnostic and the lost material true positives by reason;
- e3a_lineage_cases.csv: every scored pair with both arms;
- e3a_readweek_decoys.csv: the read-week diagnostic decoys (SIMULATED, scratch store only).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd

from forecasttrail.config import EvalCfg, ModelCfg, SimulationCfg
from forecasttrail.experiments.stats import mean_ci, resample_counts
from forecasttrail.explain import change_descriptions
from forecasttrail.forecast.calendar import iso_week, week_monday
from forecasttrail.forecast.features import InputMatrices, driver_reads
from forecasttrail.sim import SOURCE, last_known_week

READWEEK_GROUP = "readweek_decoy"
DECOY_COLUMNS = [
    "id", "kind", "cycle", "c1", "sku", "magnitude", "week", "description", "source",
    "injected", "decoy", "qty",
]  # fmt: skip
ARMS = ("old", "new")  # old = source-level explain/change, new = week-level change_lineage
METRICS = ("top1", "top3", "via_expected")
LOST_REASONS = {
    "no_reader": "carried only by a driver that does not read the altered weeks "
    "(no reading driver in the top 3)",
    "eps": "reading driver in the top 3 but |delta shap| <= epsilon",
    "other": "named, but ranked below another cause",
}


# ---------------------------------------------------------------- read-week decoys


def readweek_population(
    deltas: pd.DataFrame,
    changes: pd.DataFrame,
    cycles: Sequence[str],
    known: InputMatrices,
    eps: float,
) -> pd.DataFrame:
    """SKU x cycle transitions eligible for a read-week decoy (ADR-0022 section 1): no real
    change booked on the SKU in (c1, c2] (a model_bump at c2 AFFECTS every SKU), a read driver
    of a pair of the transition has |delta shap| > eps, and qty > 0 at c2's last known week L
    (as known at the last cycle). deltas: sku, week, c1, c2, driver, delta (read drivers only).
    Columns sku, c1, c2, qty."""
    prev = {c2: c1 for c1, c2 in itertools.pairwise(cycles)}
    bump = set(changes.loc[changes["kind"] == "model_bump", "cycle"].astype(str))
    booked = {(str(s), str(c)) for s, c in zip(changes["sku"], changes["cycle"], strict=True)}
    moved = deltas.loc[deltas["delta"].abs() > eps]
    groups = moved[["sku", "c1", "c2"]].drop_duplicates()
    sku_ix = {s: i for i, s in enumerate(known.skus)}
    week_ix = {iso_week(t.date()): j for j, t in enumerate(known.weeks)}
    rows = []
    for sku, c1, c2 in zip(groups["sku"], groups["c1"], groups["c2"], strict=True):
        if prev.get(str(c2)) != str(c1) or str(c2) in bump or (str(sku), str(c2)) in booked:
            continue
        lw = iso_week(last_known_week(str(c2)))
        q = known.qty[sku_ix[str(sku)], week_ix[lw]]
        if np.isnan(q) or q <= 0:
            continue
        rows.append({"sku": str(sku), "c1": str(c1), "c2": str(c2), "qty": float(q)})
    out = pd.DataFrame(rows, columns=pd.Index(["sku", "c1", "c2", "qty"]))
    return out.sort_values(["c2", "sku"], kind="stable").reset_index(drop=True)


def make_readweek_decoys(pop: pd.DataFrame, ev: EvalCfg, sim: SimulationCfg) -> pd.DataFrame:
    """Seeded (eval.e3a_readweek_decoy_seed) read-week decoys, distinct SKUs as in ADR-0020: a
    data_revision of week L of the transition's cycle c2, magnitude from the real revision range.
    Never applied to any data; only its Change node and ALTERS edge go into a scratch store."""
    rng = np.random.default_rng(ev.e3a_readweek_decoy_seed)
    order = rng.permutation(len(pop))
    used: set[str] = set()
    rows: list[dict[str, object]] = []
    lo, hi = sim.revision_range
    for i in order:
        if len(rows) == ev.e3a_readweek_decoys:
            break
        g = pop.iloc[int(i)]
        sku, c2 = str(g["sku"]), str(g["c2"])
        if sku in used:
            continue
        used.add(sku)
        magnitude = round(float(rng.uniform(lo, hi)), 3)
        week = iso_week(last_known_week(c2))
        desc = (
            f"Simulated: late-booked wholesale order revises {sku} sales in {week} "
            f"by {magnitude:+.0%}"
        )
        rows.append({"id": f"decoy:{c2}:readweek:{sku}", "kind": "data_revision", "cycle": c2,
                     "c1": str(g["c1"]), "sku": sku, "magnitude": magnitude, "week": week,
                     "description": desc, "source": SOURCE["data_revision"], "injected": True,
                     "decoy": True, "qty": float(g["qty"])})  # fmt: skip
    return pd.DataFrame(rows, columns=pd.Index(DECOY_COLUMNS))


def readweek_cases(decoys: pd.DataFrame, deltas: pd.DataFrame, eps: float) -> pd.DataFrame:
    """One case per pair of each decoy's transition whose forecast moved for other reasons (a
    read driver with |delta shap| > eps)."""
    moved = deltas.loc[deltas["delta"].abs() > eps, ["sku", "week", "c1", "c2"]].drop_duplicates()
    m = moved.merge(decoys[["id", "kind", "sku", "cycle", "description"]],
                    left_on=["sku", "c2"], right_on=["sku", "cycle"])  # fmt: skip
    m = m.sort_values(["id", "week"], kind="stable").reset_index(drop=True)
    return pd.DataFrame(
        {"group": READWEEK_GROUP, "unit": m["id"], "change_id": m["id"], "kind": m["kind"],
         "description": m["description"], "expected_driver": "", "sku": m["sku"],
         "week": m["week"], "c1": m["c1"], "c2": m["c2"]}
    )  # fmt: skip


# ---------------------------------------------------------------- paired comparison


def merge_arms(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Scored cases of both arms (same rows, same order) -> one frame with *_old / *_new."""
    keys = ["group", "unit", "sku", "week", "c1", "c2"]
    if not old[keys].reset_index(drop=True).equals(new[keys].reset_index(drop=True)):
        raise RuntimeError("the two E3a arms did not score the same pairs")
    cols = ["top1", "top3", "via_expected", "n_causes", "model_cause", "first_cause",
            "first_driver"]  # fmt: skip
    out = old.reset_index(drop=True).rename(columns={c: f"{c}_old" for c in cols})
    for c in cols:
        out[f"{c}_new"] = new[c].to_numpy()
    return out


def paired_row(df: pd.DataFrame, metrics: Sequence[str], ev: EvalCfg) -> dict[str, object]:
    """Unit-level means of both arms and the paired difference new - old, all with CIs from the
    same seeded unit resamples (bootstrap_seed, bootstrap_resamples)."""
    cols = [f"{m}_{a}" for m in metrics for a in ARMS]
    agg = pd.DataFrame(df.groupby("unit", sort=True)[cols].mean())
    n = len(agg)
    counts = resample_counts(n, ev.bootstrap_resamples, ev.bootstrap_seed)
    row: dict[str, object] = {"n_units": n, "n_pairs": len(df)}
    for m in metrics:
        vals = {a: np.asarray(agg[f"{m}_{a}"], dtype=float) for a in ARMS}
        vals["diff"] = vals["new"] - vals["old"]
        for name, v in vals.items():
            ci = mean_ci(v, counts, ev.ci_level) if n else None
            key = f"{m}_{name}"
            row[key] = ci.value if ci else math.nan
            row[f"{key}_lo"] = ci.lo if ci else math.nan
            row[f"{key}_hi"] = ci.hi if ci else math.nan
    return row


def compare_table(cases: pd.DataFrame, ev: EvalCfg) -> pd.DataFrame:
    """Section 'compare': the E3a tables (raw, stratified, decoys, read-week decoys, organic
    check) with both arms side by side."""
    thr = ev.e3a_effect_threshold
    rows: list[dict[str, object]] = []
    inj = cases.loc[cases["group"].isin(["data_revision", "price_change", "model_bump"])]
    for kind in ("data_revision", "price_change", "injected_sku", "model_bump"):
        sku_kinds = ["data_revision", "price_change"]
        df = inj.loc[inj["group"].isin(sku_kinds if kind == "injected_sku" else [kind])]
        rows.append({"table": "raw", "group": kind, "stratum": "all",
                     **paired_row(df, METRICS, ev)})  # fmt: skip
        material = df["effect"].abs() > thr
        for stratum, sub in ((f"|effect| > {thr:g}", df.loc[material]),
                             (f"|effect| <= {thr:g}", df.loc[~material])):  # fmt: skip
            rows.append({"table": "stratified", "group": kind, "stratum": stratum,
                         **paired_row(sub, METRICS, ev)})  # fmt: skip
    for name in ("decoy_price_change", "decoy_data_revision"):
        sub = cases.loc[cases["group"] == name]
        rows.append({"table": "decoys", "group": name, "stratum": "all",
                     **paired_row(sub, ["top1", "top3"], ev)})  # fmt: skip
        if name == "decoy_data_revision":
            edge = sub.loc[sub["has_alters"].astype(bool)]
            rows.append({"table": "decoys", "group": name, "stratum": "with an ALTERS edge",
                         **paired_row(edge, ["top1", "top3"], ev)})  # fmt: skip
    rw = cases.loc[cases["group"] == READWEEK_GROUP]
    rows.append({"table": "readweek", "group": READWEEK_GROUP, "stratum": "all",
                 **paired_row(rw, ["top1", "top3"], ev)})  # fmt: skip
    rw_edge = rw.loc[rw["has_alters"].astype(bool)]
    rows.append({"table": "readweek", "group": READWEEK_GROUP, "stratum": "with an ALTERS edge",
                 **paired_row(rw_edge, ["top1", "top3"], ev)})  # fmt: skip
    org = cases.loc[cases["group"] == "organic"].assign(
        false_attribution_old=lambda d: (d["n_causes_old"] > 0).astype(float),
        false_attribution_new=lambda d: (d["n_causes_new"] > 0).astype(float),
    )
    rows.append({"table": "check", "group": "organic", "stratum": "all",
                 **paired_row(org, ["false_attribution"], ev)})  # fmt: skip
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- gates, criteria, losses


def horizon_of(c2: str, week: str) -> int:
    return (week_monday(week) - week_monday(c2)).days // 7


def offsets(alters: pd.DataFrame, change_id: str, c2: str) -> list[tuple[int, str]]:
    """Altered weeks of a change as (offset from c2's last known week L, input: qty | price)."""
    lw = last_known_week(c2)
    sub = alters.loc[alters["id"] == change_id]
    return [((week_monday(str(w)) - lw).days // 7, str(i))
            for w, i in zip(sub["week"], sub["input"], strict=True)]  # fmt: skip


def lost_reason(  # noqa: PLR0917
    new_rows: Sequence[Mapping[str, object]],
    change_offsets: Sequence[tuple[int, str]],
    horizon: int,
    model: ModelCfg,
    eps: float,
    description: str,
) -> str:
    """Why the week-level arm lost a top-1 true positive (ADR-0022 section 4), from the
    explain/change_lineage rows of the pair: no top-3 driver reads an altered week; a reading
    driver is there but |delta| <= eps; or the change is named but below another cause. A
    driver reads the qty matrix, except `price`, which reads the price matrix."""
    reads = driver_reads(model)
    readers = []
    for r in new_rows:
        name = str(r["driver"])
        dr = reads.get(name)
        if dr is not None and any(
            dr.contains(o, horizon) and (name == "price") == (inp == "price")
            for o, inp in change_offsets
        ):
            readers.append(r)
    if any(description in change_descriptions(r) for r in new_rows):
        return "other"
    if not readers:
        return "no_reader"
    if all(abs(math.log(float(str(r["factor"])))) <= eps for r in readers):
        return "eps"
    return "other"


def carriers(rows: Sequence[Mapping[str, object]], description: str) -> list[str]:
    """Drivers whose explain row lists `description`."""
    return [str(r["driver"]) for r in rows if description in change_descriptions(r)]


S2_COLUMNS = ("top1", "top3", "n_causes", "model_cause", "first_cause", "first_driver")


def differing_pairs(cases: pd.DataFrame, group: str) -> pd.DataFrame:
    """The pairs of `group` that do not score identically in both arms (S2: top-1, top-3,
    causes, base_value cause, first cause and its driver)."""
    sub = cases.loc[cases["group"] == group]
    differ = np.zeros(len(sub), dtype=bool)
    for c in S2_COLUMNS:
        a, b = sub[f"{c}_old"].astype(str), sub[f"{c}_new"].astype(str)
        differ |= a.to_numpy() != b.to_numpy()
    return sub.loc[differ]


def bump_and_organic_identical(cases: pd.DataFrame) -> dict[str, int]:
    """S2: per group (model_bump, organic), the number of pairs that do not score identically
    in both arms (see `differing_pairs`)."""
    return {group: len(differing_pairs(cases, group)) for group in ("model_bump", "organic")}


def g2_rows(
    alters: pd.DataFrame, changes: pd.DataFrame, decoys: pd.DataFrame, last_cycle: str
) -> list[dict[str, object]]:
    """G2 from the ALTERS rows (as written; alters has id, sku, week, delta, own_sku)."""
    lw = last_known_week(last_cycle)
    real = changes.loc[changes["kind"].isin(["data_revision", "price_change"]), "id"]
    with_edge = sorted(set(alters["id"]))
    bump = changes.loc[changes["kind"] == "model_bump", "id"]
    zero_price = decoys.loc[decoys["kind"] == "price_change", "id"]
    late = sum(week_monday(str(w)) > lw for w in alters["week"])
    return [
        {"gate": "G2", "check": "real data_revision/price_change without an ALTERS edge",
         "value": int((~real.isin(with_edge)).sum()), "expected": 0},
        {"gate": "G2", "check": "model_bump with an ALTERS edge",
         "value": int(bump.isin(with_edge).sum()), "expected": 0},
        {"gate": "G2", "check": "+0% price decoy with an ALTERS edge",
         "value": int(zero_price.isin(with_edge).sum()), "expected": 0},
        {"gate": "G2", "check": "ALTERS week after the last cycle's last known week",
         "value": int(late), "expected": 0},
        {"gate": "G2", "check": "ALTERS edge outside the AFFECTS SKU's own data",
         "value": int((~alters["own_sku"].astype(bool)).sum()), "expected": 0},
    ]  # fmt: skip
