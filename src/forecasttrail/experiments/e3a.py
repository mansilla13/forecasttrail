"""E3a (WP5): are the Cypher-only explanations right?

Ground truth: data/ground_truth/changes.csv (SIMULATED, injected changes; ADR-0008). Scoring rules
(ADR-0017):
- A change booked at cycle c is scored only on the transition into c: pairs (sku, target week,
  c1 = the cycle before c, c2 = c) for every target week forecast in both cycles (3 with horizons
  1-4). Revisions persist in later cycles, so later transitions must not "find" them again (and
  explain/change only matches c1 < Change.cycle <= c2). Changes booked in the first cycle have no
  previous forecast and are reported as unscoreable.
- data_revision / price_change: one unit per change (its 3 pairs). Hit@k = the change's
  description is among the explainer's top-k causes; a unit's score is the mean over its pairs.
- model_bump AFFECTS all forecast-set SKUs: the W34 -> W35 pairs of every SKU are bump cases
  (the bump counted as correct there), one unit per SKU, and that window is excluded from the
  organic set.
- Organic pairs: consecutive-cycle pairs of a SKU with no change booked at c2, whose forecast moved
  by |log(v2 / v1)| >= eval.e3a_min_organic_change; a seeded sample of eval.e3a_organic_sample.
  False attribution = the explainer names any cause.
CIs: seeded percentile bootstrap over units (changes, bump SKUs, organic pairs).

Writes eval/results/e3a.csv (summary) and e3a_cases.csv (every scored pair).
"""

from __future__ import annotations

import itertools
import math
import time
from collections.abc import Callable, Sequence

import numpy as np
import pandas as pd

from forecasttrail.config import EvalCfg
from forecasttrail.experiments.stats import mean_ci, resample_counts
from forecasttrail.explain import BASE_VALUE, Explanation, explain_pair
from forecasttrail.forecast.calendar import planning_cycles, week_plus
from forecasttrail.graph import run_query
from forecasttrail.sim.step import CHANGES_CSV, read_changes_csv
from forecasttrail.steps import EvalContext, experiment

SKU_KINDS = ("data_revision", "price_change")
MODEL_KIND = "model_bump"
CASE_COLUMNS = [
    "group", "unit", "change_id", "kind", "description", "expected_driver",
    "sku", "week", "c1", "c2",
]  # fmt: skip

Explainer = Callable[[str, str, str, str], Explanation]


def _targets(c1: str, c2: str, horizons: Sequence[int]) -> list[str]:
    """Target weeks forecast in both cycles (the REVISES pairs of the transition)."""
    a = {week_plus(c1, h) for h in horizons}
    return sorted(t for t in (week_plus(c2, h) for h in horizons) if t in a)


def injected_cases(
    changes: pd.DataFrame, cycles: Sequence[str], skus: Sequence[str], horizons: Sequence[int]
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(cases, unscoreable): one row per scored pair of an injected change; changes booked in the
    first cycle (no previous forecast) are returned as unscoreable."""
    prev = {c2: c1 for c1, c2 in itertools.pairwise(cycles)}
    rows, skipped = [], []
    for ch in changes.to_dict("records"):
        c2 = str(ch["cycle"])
        if c2 not in prev:
            skipped.append(ch)
            continue
        c1 = prev[c2]
        kind = str(ch["kind"])
        targets = _targets(c1, c2, horizons)
        if kind == MODEL_KIND:
            units = [(f"{ch['id']}:{s}", s) for s in skus]
            expected = BASE_VALUE
        else:
            units = [(str(ch["id"]), str(ch["sku"]))]
            expected = str(ch["expected_driver"])
        for unit, sku in units:
            for week in targets:
                rows.append(
                    [kind, unit, ch["id"], kind, ch["description"], expected, sku, week, c1, c2]
                )
    cases = pd.DataFrame(rows, columns=pd.Index(CASE_COLUMNS))
    return cases, pd.DataFrame(skipped, columns=changes.columns)


def organic_pairs(
    forecasts: pd.DataFrame,
    changes: pd.DataFrame,
    cycles: Sequence[str],
    ev: EvalCfg,
) -> pd.DataFrame:
    """Seeded sample of organic revisions: consecutive-cycle pairs (same sku, target week) with no
    change booked at c2 for the SKU (a model_bump at c2 excludes the whole transition) and
    |log(v2 / v1)| >= ev.e3a_min_organic_change. Columns CASE_COLUMNS + log_change."""
    prev = {c2: c1 for c1, c2 in itertools.pairwise(cycles)}
    f = pd.DataFrame(forecasts[["sku", "cycle", "target_week", "value"]])
    f2 = pd.DataFrame(f.loc[f["cycle"].isin(list(prev))])
    f2["c1"] = [prev[str(c)] for c in f2["cycle"]]
    f1 = f.set_axis(["sku", "c1", "target_week", "v1"], axis=1)
    pairs = f2.merge(f1, on=["sku", "target_week", "c1"]).set_axis(
        ["sku", "c2", "week", "v2", "c1", "v1"], axis=1
    )
    bump_cycles = set(changes.loc[changes["kind"] == MODEL_KIND, "cycle"].astype(str))
    booked = {(str(s), str(c)) for s, c in zip(changes["sku"], changes["cycle"], strict=True)}
    keep = [
        c2 not in bump_cycles and (sku, c2) not in booked
        for sku, c2 in zip(pairs["sku"], pairs["c2"], strict=True)
    ]
    pairs = pairs.loc[keep]
    with np.errstate(divide="ignore"):
        lc = np.abs(np.log(pairs["v2"].to_numpy(float) / pairs["v1"].to_numpy(float)))
    pairs = pairs.assign(log_change=lc).loc[lc >= ev.e3a_min_organic_change]
    pairs = pairs.sort_values(["c2", "sku", "week"], kind="stable").reset_index(drop=True)
    if len(pairs) > ev.e3a_organic_sample:
        rng = np.random.default_rng(ev.bootstrap_seed)
        idx = np.sort(rng.choice(len(pairs), size=ev.e3a_organic_sample, replace=False))
        pairs = pairs.iloc[idx].reset_index(drop=True)
    return pd.DataFrame(
        {
            "group": "organic",
            "unit": [f"{s}:{w}:{a}->{b}" for s, w, a, b in
                     zip(pairs["sku"], pairs["week"], pairs["c1"], pairs["c2"], strict=True)],
            "change_id": "",
            "kind": "organic",
            "description": "",
            "expected_driver": "",
            "sku": pairs["sku"],
            "week": pairs["week"],
            "c1": pairs["c1"],
            "c2": pairs["c2"],
            "log_change": pairs["log_change"],
        }
    )  # fmt: skip


def score_cases(cases: pd.DataFrame, explain: Explainer) -> pd.DataFrame:
    """Run the explainer on every case; adds top1, top3, via_expected, n_causes, model_cause."""
    out = []
    for r in cases.to_dict("records"):
        ex = explain(str(r["sku"]), str(r["week"]), str(r["c1"]), str(r["c2"]))
        top1, top3 = ex.top(1), ex.top(3)
        desc = str(r["description"])
        hit = next((c for c in ex.causes if c.change == desc), None)
        expected = set(str(r["expected_driver"]).split("|"))
        out.append(
            {
                "top1": bool(desc) and desc in top1,
                "top3": bool(desc) and desc in top3,
                "via_expected": hit is not None and hit.driver in expected,
                "n_causes": len(ex.causes),
                "model_cause": any(c.driver == BASE_VALUE for c in ex.causes),
                "first_cause": ex.causes[0].change if ex.causes else "",
                "first_driver": ex.causes[0].driver if ex.causes else "",
            }
        )
    return pd.concat([cases.reset_index(drop=True), pd.DataFrame(out)], axis=1)


def summarize(scored: pd.DataFrame, unscoreable: pd.DataFrame, ev: EvalCfg) -> pd.DataFrame:
    """One row per group: unit-level means with seeded bootstrap CIs over units."""
    groups: list[tuple[str, pd.DataFrame]] = [
        (k, scored.loc[scored["group"] == k]) for k in (*SKU_KINDS, MODEL_KIND)
    ]
    groups.insert(2, ("injected_sku", scored.loc[scored["group"].isin(SKU_KINDS)]))
    groups.append(("organic", scored.loc[scored["group"] == "organic"]))
    rows = []
    for name, df in groups:
        per_unit = pd.DataFrame(
            df.groupby("unit", sort=True)[
                ["top1", "top3", "via_expected", "n_causes", "model_cause"]
            ].mean()
        )
        per_unit["silent"] = df.groupby("unit", sort=True)["n_causes"].max() == 0
        n = len(per_unit)
        counts = resample_counts(n, ev.bootstrap_resamples, ev.bootstrap_seed)
        row: dict[str, object] = {"group": name, "n_units": n, "n_pairs": len(df)}
        metrics = (
            ["false_attribution", "model_attribution"]
            if name == "organic"
            else ["top1", "top3", "via_expected"]
        )
        for m in metrics:
            col = {"false_attribution": "n_causes", "model_attribution": "model_cause"}.get(m, m)
            vals = np.asarray(per_unit[col], dtype=float)
            if m in ("false_attribution", "model_attribution"):
                vals = (vals > 0).astype(float)
            ci = mean_ci(vals, counts, ev.ci_level) if n else None
            row[m] = ci.value if ci else math.nan
            row[f"{m}_lo"] = ci.lo if ci else math.nan
            row[f"{m}_hi"] = ci.hi if ci else math.nan
            if m == "false_attribution" and n:
                row["false_attribution_upper_rule3"] = 3.0 / n if ci and ci.value == 0 else math.nan
        if name in SKU_KINDS:
            row["n_unscoreable"] = int((unscoreable["kind"] == name).sum())
        rows.append(row)
    return pd.DataFrame(rows)


@experiment("e3a")
def e3a(ctx: EvalContext) -> pd.DataFrame:
    cfg, ev = ctx.cfg, ctx.cfg.eval
    changes = read_changes_csv(cfg.paths.ground_truth_dir / CHANGES_CSV)
    cycles = [c.id for c in planning_cycles(cfg.cycles, cfg.model)]
    t0 = time.perf_counter()
    with ctx.read_store() as conn:
        forecasts = pd.DataFrame(run_query(conn, "sim/statistical_forecasts"))
        skus = sorted(forecasts["sku"].astype(str).unique())
        cases, unscoreable = injected_cases(changes, cycles, skus, cfg.cycles.horizons)
        organic = organic_pairs(forecasts, changes, cycles, ev)
        all_cases = pd.concat([cases, organic], ignore_index=True)

        def explain(sku: str, week: str, c1: str, c2: str) -> Explanation:
            return explain_pair(conn, sku, week, c1, c2)

        scored = score_cases(all_cases, explain)
    seconds = time.perf_counter() - t0
    ctx.results_dir.mkdir(parents=True, exist_ok=True)
    scored.to_csv(ctx.results_dir / "e3a_cases.csv", index=False)
    table = summarize(scored, unscoreable, ev).assign(
        simulated=True,
        bootstrap_resamples=ev.bootstrap_resamples,
        ci_level=ev.ci_level,
    )
    cols = [c for c in ("group", "n_units", "n_pairs", "top1", "top1_lo", "top1_hi", "top3",
                        "top3_lo", "top3_hi", "false_attribution") if c in table]  # fmt: skip
    ctx.console.print(table[cols].round(3).to_string(index=False))
    ctx.console.print(
        f"E3a: {len(scored):,} explain/change calls in {seconds:.1f} s "
        f"({1000 * seconds / max(len(scored), 1):.1f} ms each); "
        f"{len(unscoreable)} changes booked in the first cycle are unscoreable."
    )
    return table
