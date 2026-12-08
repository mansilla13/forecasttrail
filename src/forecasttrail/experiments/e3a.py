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
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import relate

from forecasttrail.config import EvalCfg, ModelCfg, ProjectConfig, SimulationCfg
from forecasttrail.experiments import backtest_runs
from forecasttrail.experiments.e3a_lineage import (
    LOST_REASONS,
    bump_and_organic_identical,
    carriers,
    compare_table,
    g2_rows,
    horizon_of,
    lost_reason,
    make_readweek_decoys,
    merge_arms,
    offsets,
    readweek_cases,
    readweek_population,
)
from forecasttrail.experiments.stats import mean_ci, resample_counts
from forecasttrail.explain import (
    BASE_VALUE,
    Explanation,
    explain_pair,
    explain_pair_lineage,
    lineage_rows,
)
from forecasttrail.forecast.backtest import BacktestInputs
from forecasttrail.forecast.calendar import iso_week, planning_cycles, week_plus
from forecasttrail.forecast.counterfactual import change_effects
from forecasttrail.graph import open_store, run_query, transaction
from forecasttrail.sim import SOURCE, last_known_week
from forecasttrail.sim.lineage import change_alters, known_matrices
from forecasttrail.sim.step import CHANGES_CSV, alters_rows, read_changes_csv
from forecasttrail.steps import EvalContext, experiment

SKU_KINDS = ("data_revision", "price_change")
MODEL_KIND = "model_bump"
CASE_COLUMNS = [
    "group", "unit", "change_id", "kind", "description", "expected_driver",
    "sku", "week", "c1", "c2",
]  # fmt: skip

DECOY_COLUMNS = [
    "id", "kind", "cycle", "c1", "sku", "magnitude", "week", "description", "source",
    "injected", "decoy",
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


def organic_candidates(
    forecasts: pd.DataFrame,
    changes: pd.DataFrame,
    cycles: Sequence[str],
    ev: EvalCfg,
) -> pd.DataFrame:
    """Every organic revision: consecutive-cycle pairs (same sku, target week) with no change
    booked at c2 for the SKU (a model_bump at c2 excludes the whole transition) and
    |log(v2 / v1)| >= ev.e3a_min_organic_change. Columns sku, week, c1, c2, log_change."""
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
    return pd.DataFrame(pairs[["sku", "week", "c1", "c2", "log_change"]])


def _pair_cases(pairs: pd.DataFrame, group: str, units: Sequence[str]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "group": group,
            "unit": list(units),
            "change_id": "",
            "kind": group,
            "description": "",
            "expected_driver": "",
            "sku": pairs["sku"].to_numpy(),
            "week": pairs["week"].to_numpy(),
            "c1": pairs["c1"].to_numpy(),
            "c2": pairs["c2"].to_numpy(),
            "log_change": pairs["log_change"].to_numpy(),
        }
    )


def organic_pairs(
    forecasts: pd.DataFrame,
    changes: pd.DataFrame,
    cycles: Sequence[str],
    ev: EvalCfg,
) -> pd.DataFrame:
    """Seeded sample (ev.e3a_sample_seed) of ev.e3a_organic_sample organic pairs: the
    implementation check (no cause can be named: changes must AFFECT the SKU in the window)."""
    pairs = organic_candidates(forecasts, changes, cycles, ev)
    if len(pairs) > ev.e3a_organic_sample:
        rng = np.random.default_rng(ev.e3a_sample_seed)
        idx = np.sort(rng.choice(len(pairs), size=ev.e3a_organic_sample, replace=False))
        pairs = pairs.iloc[idx].reset_index(drop=True)
    units = [f"{s}:{w}:{a}->{b}" for s, w, a, b in
             zip(pairs["sku"], pairs["week"], pairs["c1"], pairs["c2"], strict=True)]  # fmt: skip
    return _pair_cases(pairs, "organic", units)


# ---------------------------------------------------------------- decoys (ADR-0020)


def decoy_offset_ok(offset: int, model: ModelCfg, horizons: Sequence[int]) -> bool:
    """True if a week `offset` weeks before the last known week is read by no prediction-row
    feature: outside every non-seasonal lag and rolling window and outside the target-aligned
    seasonal lag (lead = horizon + 1, week = last known + lead - season_length)."""
    plain = [k - 1 for k in model.lags if k != model.season_length]
    windows = [w - 1 for w in model.rolling_windows]
    seasonal = {model.season_length - (h + 1) for h in horizons}
    return offset > max(plain + windows) and offset not in seasonal


def make_decoys(candidates: pd.DataFrame, ev: EvalCfg, sim: SimulationCfg) -> pd.DataFrame:
    """Seeded decoy changes on organic (sku, c2) transitions, distinct SKUs, e3a_decoys_per_kind
    per kind: a +0% price change and a revision of one week e3a_decoy_revision_offset weeks
    before the cycle's last known week. Columns: DECOY_COLUMNS."""
    groups = pd.DataFrame(candidates[["sku", "c1", "c2"]]).drop_duplicates()
    groups = groups.sort_values(by=["c2", "sku"])
    groups = groups.reset_index(drop=True)
    rng = np.random.default_rng([ev.e3a_sample_seed, 1])
    order = rng.permutation(len(groups))
    used: set[str] = set()
    rows: list[dict[str, object]] = []
    for kind in ("price_change", "data_revision"):
        n = 0
        for i in order:
            if n == ev.e3a_decoys_per_kind:
                break
            g = groups.iloc[int(i)]
            sku, c2 = str(g["sku"]), str(g["c2"])
            if sku in used:
                continue
            used.add(sku)
            n += 1
            if kind == "price_change":
                magnitude, week = 0.0, ""
                desc = f"Simulated: list price of {sku} changed by {magnitude:+.0%} from {c2} on"
                source = SOURCE["price_change"]
            else:
                lo, hi = sim.revision_range
                magnitude = round(float(rng.uniform(lo, hi)), 3)
                w = last_known_week(c2) - timedelta(weeks=ev.e3a_decoy_revision_offset)
                week = iso_week(w)
                desc = (
                    f"Simulated: late-booked wholesale order revises {sku} sales in {week} "
                    f"by {magnitude:+.0%}"
                )
                source = SOURCE["data_revision"]
            rows.append({"id": f"decoy:{c2}:{kind}:{sku}", "kind": kind, "cycle": c2,
                         "c1": str(g["c1"]), "sku": sku, "magnitude": magnitude, "week": week,
                         "description": desc, "source": source, "injected": True,
                         "decoy": True})  # fmt: skip
    return pd.DataFrame(rows, columns=pd.Index(DECOY_COLUMNS))


def decoy_cases(decoys: pd.DataFrame, candidates: pd.DataFrame) -> pd.DataFrame:
    """One case per moved pair of each decoy's (sku, c2) transition; description = the decoy's."""
    m = candidates.merge(decoys[["id", "kind", "sku", "cycle", "description"]],
                         left_on=["sku", "c2"], right_on=["sku", "cycle"])  # fmt: skip
    return pd.DataFrame(
        {
            "group": "decoy_" + m["kind"],
            "unit": m["id"],
            "change_id": m["id"],
            "kind": m["kind"],
            "description": m["description"],
            "expected_driver": "",
            "sku": m["sku"],
            "week": m["week"],
            "c1": m["c1"],
            "c2": m["c2"],
            "log_change": m["log_change"],
        }
    )


@contextmanager
def scratch_store(src: Path, tmp_root: Path, forbidden: Sequence[Path]) -> Iterator[Path]:
    """A throwaway copy of the store `src` under tmp_root (removed afterwards).

    The target is always a fresh temporary directory, so it can never be the working or
    committed store; the `forbidden` check is defence in depth against a future change of the
    target. Callers check afterwards that `src` holds no decoy (`assert_no_decoys`)."""
    tmp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="e3a-decoys-", dir=tmp_root) as tmp:
        target = Path(tmp) / "store"
        if any(target.resolve() == f.resolve() for f in forbidden):
            raise RuntimeError(f"refusing to write decoys into {target}")
        shutil.copytree(src, target)
        yield target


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


def _unit_row(df: pd.DataFrame, metrics: Sequence[str], ev: EvalCfg) -> dict[str, object]:
    """n_units, n_pairs and, per metric, the unit-level mean with a seeded bootstrap CI (a unit's
    value = mean over its pairs). Metrics: columns of `df`, or false_attribution /
    model_attribution (unit has any cause / any base_value cause)."""
    agg = pd.DataFrame(
        df.groupby("unit", sort=True)[
            ["top1", "top3", "via_expected", "n_causes", "model_cause"]
        ].mean()
    )
    n = len(agg)
    counts = resample_counts(n, ev.bootstrap_resamples, ev.bootstrap_seed)
    row: dict[str, object] = {"n_units": n, "n_pairs": len(df)}
    for m in metrics:
        col = {"false_attribution": "n_causes", "model_attribution": "model_cause"}.get(m, m)
        vals = np.asarray(agg[col], dtype=float) if n else np.array([])
        if m in ("false_attribution", "model_attribution"):
            vals = (vals > 0).astype(float)
        ci = mean_ci(vals, counts, ev.ci_level) if n else None
        row[m] = ci.value if ci else math.nan
        row[f"{m}_lo"] = ci.lo if ci else math.nan
        row[f"{m}_hi"] = ci.hi if ci else math.nan
        if ci is not None and ci.value == 0:  # degenerate bootstrap: one-sided upper bound
            row[f"{m}_upper"] = -math.log(1.0 - ev.ci_level) / n
    return row


def summarize(scored: pd.DataFrame, unscoreable: pd.DataFrame, ev: EvalCfg) -> pd.DataFrame:
    """Round-1 table (section 'raw'; the organic line is section 'check'): one row per group."""
    groups: list[tuple[str, pd.DataFrame]] = [
        (k, scored.loc[scored["group"] == k]) for k in (*SKU_KINDS, MODEL_KIND)
    ]
    groups.insert(2, ("injected_sku", scored.loc[scored["group"].isin(SKU_KINDS)]))
    rows = []
    for name, df in groups:
        row = {"section": "raw", "group": name, "stratum": "all",
               **_unit_row(df, ["top1", "top3", "via_expected"], ev)}  # fmt: skip
        if name in SKU_KINDS:
            row["n_unscoreable"] = int((unscoreable["kind"] == name).sum())
        if "effect" in df:
            row["median_abs_effect"] = float(df["effect"].abs().median())
        rows.append(row)
    organic = scored.loc[scored["group"] == "organic"]
    rows.append({"section": "check", "group": "organic", "stratum": "all",
                 **_unit_row(organic, ["false_attribution", "model_attribution"], ev)})  # fmt: skip
    return pd.DataFrame(rows)


def stratify(scored: pd.DataFrame, ev: EvalCfg) -> pd.DataFrame:
    """Section 'stratified': per kind, top-1/top-3 for pairs with |effect| above / at most
    ev.e3a_effect_threshold (unit = change, or SKU for the bump)."""
    thr = ev.e3a_effect_threshold
    rows = []
    kinds = [*SKU_KINDS, "injected_sku", MODEL_KIND]
    for kind in kinds:
        df = scored.loc[scored["group"].isin(SKU_KINDS if kind == "injected_sku" else [kind])]
        material = df["effect"].abs() > thr
        for stratum, sub in ((f"|effect| > {thr:g}", df.loc[material]),
                             (f"|effect| <= {thr:g}", df.loc[~material])):  # fmt: skip
            row = {"section": "stratified", "group": kind, "stratum": stratum,
                   **_unit_row(sub, ["top1", "top3", "via_expected"], ev)}  # fmt: skip
            row["median_abs_effect"] = float(sub["effect"].abs().median()) if len(sub) else math.nan
            rows.append(row)
    return pd.DataFrame(rows)


def decoy_summary(scored: pd.DataFrame, ev: EvalCfg) -> pd.DataFrame:
    """Section 'decoys': share of decoys named among the top-1 / top-3 causes (= false
    attribution at k), per decoy kind and overall."""
    rows = []
    dec = scored.loc[scored["group"].str.startswith("decoy_")]
    for name in ("decoy_price_change", "decoy_data_revision", "decoys"):
        sub = dec if name == "decoys" else dec.loc[dec["group"] == name]
        row = {"section": "decoys", "group": name, "stratum": "all",
               **_unit_row(sub, ["top1", "top3"], ev)}  # fmt: skip
        rows.append(row)
    return pd.DataFrame(rows)


def _write_decoys(
    path: Path, decoys: pd.DataFrame, alters: list[dict[str, object]] | None = None
) -> int:
    """Write the decoy Changes and (ADR-0022) their ALTERS edges into the scratch store at
    `path`, both through the queries used for real changes' lineage."""
    conn = open_store(path)
    try:
        rows = pd.DataFrame(
            decoys[["id", "kind", "cycle", "sku", "magnitude", "description", "source"]]
        )
        with transaction(conn) as tx:
            run_query(tx, "eval/decoy_changes", {"rows": rows.to_dict("records")})
            if alters:
                run_query(tx, "load/change_alters", {"rows": alters})
        return int(run_query(conn, "eval/decoy_count")[0]["n"])
    finally:
        conn.close()


def assert_no_decoys(conn: relate.Connection) -> None:
    """Raise if the store behind `conn` holds decoy changes (E3a reads only decoy-free stores;
    decoys belong in a scratch copy, ADR-0020)."""
    n = int(run_query(conn, "eval/decoy_count")[0]["n"])
    if n:
        raise RuntimeError(
            f"the store holds {n} decoy changes; decoys belong in a scratch copy (ADR-0020)"
        )


def score_decoys(
    ctx: EvalContext,
    decoys: pd.DataFrame,
    cases: pd.DataFrame,
    alters: list[dict[str, object]] | None = None,
    eps: float | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    """Write the decoys (and their ALTERS edges) into a scratch copy of the store, explain their
    pairs there with explain/change and, given `eps`, explain/change_lineage (ADR-0022), then
    check that the source store is unmodified (no decoy in it)."""
    paths = ctx.cfg.paths
    forbidden = [paths.working_store, paths.committed_store, ctx.store]
    scored = _score_in_scratch(ctx.store, paths.tmp_stores, forbidden, decoys, cases, alters, eps)
    with ctx.read_store() as conn:
        assert_no_decoys(conn)
    return scored


def _score_in_scratch(  # noqa: PLR0917
    src: Path,
    tmp_root: Path,
    forbidden: Sequence[Path],
    decoys: pd.DataFrame,
    cases: pd.DataFrame,
    alters: list[dict[str, object]] | None = None,
    eps: float | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    with scratch_store(src, tmp_root, forbidden) as scratch:
        n = _write_decoys(scratch, decoys, alters)
        if n != len(decoys):
            raise RuntimeError(f"scratch store holds {n} decoys, expected {len(decoys)}")
        conn = open_store(scratch, read_only=True)
        try:

            def explain(sku: str, week: str, c1: str, c2: str) -> Explanation:
                return explain_pair(conn, sku, week, c1, c2)

            old = score_cases(cases, explain)
            if eps is None:
                return old, None

            def explain_new(sku: str, week: str, c1: str, c2: str) -> Explanation:
                return explain_pair_lineage(conn, sku, week, c1, c2, eps)

            return old, score_cases(cases, explain_new)
        finally:
            conn.close()


def attach_effects(cases: pd.DataFrame, effects: pd.DataFrame) -> pd.DataFrame:
    e = effects.set_axis(
        ["change_id", "kind_e", "sku", "week", "value", "value_cf", "effect"], axis=1
    )
    out = cases.merge(e.drop(columns=["kind_e"]), on=["change_id", "sku", "week"], how="left")
    if bool(out["effect"].isna().to_numpy().any()):
        raise RuntimeError("a scored pair has no counterfactual effect")
    return out


@experiment("e3a")
def e3a(ctx: EvalContext) -> pd.DataFrame:
    cfg, ev = ctx.cfg, ctx.cfg.eval
    eps = cfg.explain.lineage_epsilon
    if not decoy_offset_ok(ev.e3a_decoy_revision_offset, cfg.model, cfg.cycles.horizons):
        raise ValueError("eval.e3a_decoy_revision_offset falls inside a feature window")
    changes = read_changes_csv(cfg.paths.ground_truth_dir / CHANGES_CSV)
    planned = planning_cycles(cfg.cycles, cfg.model)
    cycles = [c.id for c in planned]
    t0 = time.perf_counter()
    with ctx.read_store() as conn:
        forecasts = pd.DataFrame(run_query(conn, "sim/statistical_forecasts"))
        forecasts["sku"] = forecasts["sku"].astype(str)
        assert_no_decoys(conn)
        skus = sorted(forecasts["sku"].unique())
        cases, unscoreable = injected_cases(changes, cycles, skus, cfg.cycles.horizons)
        candidates = organic_candidates(forecasts, changes, cycles, ev)
        organic = organic_pairs(forecasts, changes, cycles, ev)

        def explain(sku: str, week: str, c1: str, c2: str) -> Explanation:
            return explain_pair(conn, sku, week, c1, c2)

        def explain_new(sku: str, week: str, c1: str, c2: str) -> Explanation:
            return explain_pair_lineage(conn, sku, week, c1, c2, eps)

        all_cases = pd.concat([cases, organic], ignore_index=True)
        scored = score_cases(all_cases, explain)
        t_explain = time.perf_counter() - t0
        scored_new = score_cases(all_cases, explain_new)
        t_lineage = time.perf_counter() - t0 - t_explain
        deltas, stored_alters = _lineage_reads(conn, cycles)
        inp = backtest_runs.inputs(ctx)
        t1 = time.perf_counter()
        effects, refit = change_effects(
            conn, cfg, planned, inp.sales, inp.prices, inp.skus, changes, forecasts,
            backtest_runs.tm_cache(ctx),
        )  # fmt: skip
        t_cf = time.perf_counter() - t1
        decoys = make_decoys(candidates, ev, cfg.simulation)
        t2 = time.perf_counter()
        pop, rw_decoys, alters = _lineage_decoys(ctx, inp, changes, cycles, deltas, decoys)
        t_alters = time.perf_counter() - t2
        dec_cases = decoy_cases(decoys, candidates)
        rw_cases = readweek_cases(rw_decoys, deltas, eps)
        lost = _lost_pairs(scored, scored_new, effects, ev)
        lost_rows = _lost_rows(conn, lost, eps)
    t3 = time.perf_counter()
    (scored_decoys, scored_decoys_new), (scored_rw, scored_rw_new) = (
        score_decoys(ctx, d, c, alters_rows(alters.loc[alters["id"].isin(d["id"])]), eps)
        for d, c in ((decoys, dec_cases), (rw_decoys, rw_cases))
    )
    t_decoys = time.perf_counter() - t3

    injected = attach_effects(scored.loc[scored["group"] != "organic"], effects)
    scored = pd.concat(
        [injected, scored.loc[scored["group"] == "organic"], scored_decoys], ignore_index=True
    )
    previous = _write_source_files(ctx.results_dir, scored, decoys, refit)
    table = _source_table(injected, scored, scored_decoys, unscoreable, cases, changes, cycles,
                          refit, ev)  # fmt: skip
    cols = ["section", "group", "stratum", "n_units", "n_pairs", "top1", "top3"]
    ctx.console.print(table[cols].round(3).to_string(index=False))

    # ---- week-level arm (ADR-0022): written to its own files; the outputs above are unchanged
    assert scored_decoys_new is not None and scored_rw_new is not None
    run = LineageRun(
        scored=scored, scored_rw=scored_rw,
        scored_new=pd.concat([scored_new, scored_decoys_new, scored_rw_new], ignore_index=True),
        injected=injected, changes=changes, decoys=decoys, rw_decoys=rw_decoys, pop=pop,
        alters=alters, stored_alters=stored_alters, lost=lost, lost_rows=lost_rows,
        cycles=cycles, table=table, previous=previous,
        seconds={"explain_old": t_explain, "explain_new": t_lineage, "alters": t_alters,
                 "decoys": t_decoys},
    )  # fmt: skip
    write_lineage(ctx, run)
    ctx.console.print(
        f"E3a: explain {t_explain:.1f} s ({len(all_cases):,} calls), week-level explain "
        f"{t_lineage:.1f} s, counterfactual refits {t_cf:.1f} s ({len(refit)} cycles, max "
        f"|refit/stored - 1| = {refit['max_rel_diff'].max():.2e}), ALTERS diff {t_alters:.1f} s, "
        f"decoys {t_decoys:.1f} s ({len(decoys)} + {len(rw_decoys)} read-week decoys, "
        f"{len(scored_decoys)} + {len(scored_rw)} pairs, scratch stores removed)."
    )
    return table


def _source_table(  # noqa: PLR0917
    injected: pd.DataFrame,
    scored: pd.DataFrame,
    scored_decoys: pd.DataFrame,
    unscoreable: pd.DataFrame,
    cases: pd.DataFrame,
    changes: pd.DataFrame,
    cycles: Sequence[str],
    refit: pd.DataFrame,
    ev: EvalCfg,
) -> pd.DataFrame:
    """e3a.csv: the source-level (explain/change) table of ADR-0017/0020, unchanged."""
    bump = changes.loc[changes["kind"] == MODEL_KIND, "cycle"].astype(str)
    prev = dict(zip(cycles[1:], cycles, strict=False))
    bump_window = f"{prev[bump.iloc[0]]} -> {bump.iloc[0]}" if len(bump) else ""
    first = cases.groupby("unit").size()
    price = injected.loc[injected["group"] == "price_change"]
    zero = price["effect"].to_numpy(dtype=float) == 0.0  # price moved, forecast did not
    table = pd.concat(
        [summarize(injected, unscoreable, ev), stratify(injected, ev),
         decoy_summary(scored_decoys, ev),
         summarize(scored.loc[scored["group"] == "organic"], unscoreable, ev).tail(1)],
        ignore_index=True,
    )  # fmt: skip
    table = table.drop_duplicates(subset=["section", "group", "stratum"], keep="last")
    table = table.assign(
        simulated=True,
        bootstrap_resamples=ev.bootstrap_resamples,
        ci_level=ev.ci_level,
        effect_threshold=ev.e3a_effect_threshold,
        target_weeks_per_change=int(first.max()) if len(first) else 0,
        bump_window=bump_window,
        decoys_per_kind=ev.e3a_decoys_per_kind,
        decoy_revision_offset=ev.e3a_decoy_revision_offset,
        refit_max_rel_diff=float(refit["max_rel_diff"].max()),
        refit_cycles=len(refit),
        price_pairs=len(price),
        price_pairs_zero_effect=int(zero.sum()),
        price_changes_zero_effect=int(price.loc[zero, "unit"].nunique()),
        price_pairs_zero_effect_named=int(price.loc[zero, "top1"].astype(bool).sum()),
    ).reset_index(drop=True)
    return table


def _write_source_files(
    results: Path, scored: pd.DataFrame, decoys: pd.DataFrame, refit: pd.DataFrame
) -> dict[str, str | None]:
    """Write e3a_cases/e3a_decoys/e3a_refit.csv; return the previous text of e3a.csv and of
    e3a_decoys.csv (None if absent) for gate G0 (ADR-0022)."""
    results.mkdir(parents=True, exist_ok=True)
    prev = {}
    for name in ("e3a", "e3a_decoys"):
        path = results / f"{name}.csv"
        prev[name] = path.read_text(encoding="utf-8") if path.is_file() else None
    for name, df in (("e3a_cases", scored), ("e3a_decoys", decoys), ("e3a_refit", refit)):
        df.to_csv(results / f"{name}.csv", index=False)
    return prev


def g0_rows(run: LineageRun, results: Path) -> list[dict[str, object]]:
    """G0: the source-level arm reproduces, byte for byte, the e3a.csv and e3a_decoys.csv that
    were in the results directory when this run started (the committed files on a clean checkout;
    not compared with git, so after one run it checks run-to-run reproducibility only). Not
    checked when there was no previous file, e.g. a fresh results directory."""
    now = {"e3a": run.table.to_csv(index=False),
           "e3a_decoys": (results / "e3a_decoys.csv").read_text(encoding="utf-8")}  # fmt: skip
    rows: list[dict[str, object]] = []
    for name, text in now.items():
        before = run.previous.get(name)
        rows.append({"section": "gate",
                     "name": f"G0: {name}.csv identical to the previous file",
                     "value": "not checked (no previous file)" if before is None
                     else int(before != text),
                     "passed": None if before is None else before == text})  # fmt: skip
    return rows


def _lineage_reads(
    conn: relate.Connection, cycles: Sequence[str]
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(read-driver deltas of every consecutive-cycle pair, the store's ALTERS rows)."""
    deltas = pd.concat(
        [pd.DataFrame(run_query(conn, "eval/pair_driver_deltas", {"c1": c1, "c2": c2}))
         .assign(c1=c1, c2=c2) for c1, c2 in itertools.pairwise(cycles)],
        ignore_index=True,
    )  # fmt: skip
    return deltas, pd.DataFrame(run_query(conn, "sim/change_alters"))


def _lineage_decoys(  # noqa: PLR0917
    ctx: EvalContext,
    inp: BacktestInputs,
    changes: pd.DataFrame,
    cycles: Sequence[str],
    deltas: pd.DataFrame,
    decoys: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(read-week population, read-week decoys, ALTERS rows of the real changes and of all
    decoys), by the diff of sim.lineage.change_alters (ADR-0022)."""
    cfg = ctx.cfg
    eps = cfg.explain.lineage_epsilon
    known = known_matrices(inp.sales, inp.prices, changes, cycles[-1], inp.skus)
    pop = readweek_population(deltas, changes, cycles, known, eps)
    rw_decoys = make_readweek_decoys(pop, cfg.eval, cfg.simulation)
    alters = change_alters(
        inp.sales, inp.prices, changes, cycles[-1], inp.skus,
        decoys=pd.DataFrame(pd.concat([decoys, rw_decoys[list(decoys.columns)]])),
    )  # fmt: skip
    return pop, rw_decoys, alters


def _order_like(new: pd.DataFrame, old: pd.DataFrame) -> pd.DataFrame:
    """new arm rows in the old arm's order (organic and injected rows were concatenated in a
    different order there)."""
    keys = ["group", "unit", "sku", "week", "c1", "c2"]
    out = old[keys].merge(new, on=keys, how="left", validate="one_to_one")
    return out


def _lost_rows(
    conn: relate.Connection, lost: pd.DataFrame, eps: float
) -> dict[Any, dict[str, list[dict[str, Any]]]]:
    """explain/change_lineage ('new') and explain/change ('old') rows of each lost pair (for its
    loss reason and the driver that carried it in the old arm)."""
    out = {}
    for i, r in lost.iterrows():
        params = {"sku": r["sku"], "week": r["week"], "c1": r["c1"], "c2": r["c2"]}
        out[i] = {"new": lineage_rows(conn, {**params, "eps": eps}),
                  "old": run_query(conn, "explain/change", params)}  # fmt: skip
    return out


def _lost_pairs(
    old: pd.DataFrame, new: pd.DataFrame, effects: pd.DataFrame, ev: EvalCfg
) -> pd.DataFrame:
    """Material pairs (|effect| > threshold) of data_revision / price_change changes named top-1
    by the source-level arm but not by the week-level arm."""
    keys = ["group", "unit", "change_id", "description", "sku", "week", "c1", "c2"]
    m = old[[*keys, "top1"]].merge(new[[*keys, "top1"]], on=keys, suffixes=("_old", "_new"))
    m = m.loc[m["group"].isin(SKU_KINDS)]
    e = pd.DataFrame(effects[["change_id", "sku", "target_week", "effect"]]).set_axis(
        ["change_id", "sku", "week", "effect"], axis=1
    )
    m = m.merge(e, on=["change_id", "sku", "week"], how="left")
    sel = (m["effect"].abs() > ev.e3a_effect_threshold) & m["top1_old"] & ~m["top1_new"]
    return pd.DataFrame(m.loc[sel]).reset_index(drop=True)


def lineage_table(
    both: pd.DataFrame,
    ev: EvalCfg,
    cfg: ProjectConfig,
    run: LineageRun,
    g0: list[dict[str, object]],
    *,
    zero_named: int,
) -> pd.DataFrame:
    """e3a_lineage.csv: section 'compare' (both arms, paired diff), 'gate' (G2, G3), 'criterion'
    (S1, S2), 'lost' (material true positives lost, by reason), 'note' (reported numbers)."""
    eps = cfg.explain.lineage_epsilon
    alters, lost = run.alters, run.lost
    compare = compare_table(both, ev).assign(section="compare")
    rows: list[dict[str, object]] = list(g0)
    real_alters = alters.loc[~alters["id"].str.startswith("decoy:")]
    for g in g2_rows(alters, run.changes, run.decoys, run.cycles[-1]):
        rows.append({"section": "gate", "name": f"{g['gate']}: {g['check']}", "value": g["value"],
                     "passed": g["value"] == g["expected"]})  # fmt: skip
    same = _same_alters(real_alters, run.stored_alters)
    rows.append({"section": "gate", "name": "G2: ALTERS edges in the store equal the diff",
                 "value": int(not same), "passed": same})  # fmt: skip
    for name in ("decoy_price_change", "decoy_data_revision"):
        sub = both.loc[both["group"] == name]
        for k in ("top1", "top3"):
            v = float(pd.DataFrame(sub.groupby("unit")[f"{k}_new"].mean()).to_numpy().mean())
            rows.append({"section": "gate",
                         "name": f"G3: {name} false attribution {k} (week-level, by construction)",
                         "value": v, "passed": v == 0.0})  # fmt: skip
    thr = ev.e3a_effect_threshold
    for kind in SKU_KINDS:
        r = compare.loc[(compare["table"] == "stratified") & (compare["group"] == kind)
                        & (compare["stratum"] == f"|effect| > {thr:g}")].iloc[0]  # fmt: skip
        drop = float(r["top1_old"]) - float(r["top1_new"])
        lim = ev.e3a_lineage_s1_max_drop
        rows.append({"section": "criterion",
                     "name": f"S1: {kind} material top-1 drop (old - new) <= {lim:.2f}",
                     "value": drop, "passed": drop <= lim + 1e-12})  # fmt: skip
    for group, n_diff in bump_and_organic_identical(both).items():
        rows.append({"section": "criterion", "name": f"S2: {group} pairs identical in both arms",
                     "value": n_diff, "passed": n_diff == 0})  # fmt: skip
    reasons, carried = [], []
    for i, r in lost.iterrows():
        offs = offsets(alters, str(r["change_id"]), str(r["c2"]))
        h = horizon_of(str(r["c2"]), str(r["week"]))
        rows_i, desc = run.lost_rows[i], str(r["description"])
        reasons.append(lost_reason(rows_i["new"], offs, h, cfg.model, eps, desc))
        carried.append("+".join(carriers(rows_i["old"], desc)))
    lost = lost.assign(reason=reasons, old_driver=carried)
    for kind in SKU_KINDS:
        for key, text in LOST_REASONS.items():
            sub = lost.loc[(lost["group"] == kind) & (lost["reason"] == key)]
            rows.append({"section": "lost", "name": f"{kind}: {text}", "value": len(sub),
                         "units": int(sub["unit"].nunique()), "kind": kind, "reason": key,
                         "pairs": _pairs_text(sub)})  # fmt: skip
    rows.append({"section": "note", "name": "zero-effect price pairs named top-1 (week-level)",
                 "value": zero_named})  # fmt: skip
    bump = both.loc[both["group"] == "model_bump"]
    for arm in ("old", "new"):
        rows.append({"section": "note",
                     "name": f"model_bump pairs whose base_value row carries the bump ({arm})",
                     "value": int(bump[f"model_cause_{arm}"].astype(bool).sum())})  # fmt: skip
    rows.append({"section": "note", "name": "real changes with an ALTERS edge",
                 "value": int(real_alters["id"].nunique())})  # fmt: skip
    return pd.concat([compare, pd.DataFrame(rows)], ignore_index=True)


def _pairs_text(df: pd.DataFrame) -> str:
    """'change week (old arm's carrying driver)' per pair."""
    return "; ".join(f"{u} {w} ({d})" for u, w, d in
                     zip(df["unit"], df["week"], df["old_driver"], strict=True))  # fmt: skip


def _same_alters(diff: pd.DataFrame, stored: pd.DataFrame) -> bool:
    if stored.empty:
        return diff.empty
    cols = ["id", "week", "delta"]
    a = pd.DataFrame(diff[cols]).sort_values(by=["id", "week"]).reset_index(drop=True)
    b = pd.DataFrame(stored[cols]).sort_values(by=["id", "week"]).reset_index(drop=True)
    return len(a) == len(b) and bool(
        (a["id"] == b["id"]).all()
        and (a["week"] == b["week"]).all()
        and np.allclose(a["delta"], b["delta"], rtol=0, atol=1e-12)
    )


@dataclass(frozen=True)
class LineageRun:
    """What E3a collected for the week-level arm (ADR-0022)."""

    scored: pd.DataFrame  # source-level arm: injected (with effects), organic, decoys
    scored_rw: pd.DataFrame  # source-level arm: read-week decoys
    scored_new: pd.DataFrame  # week-level arm: the same pairs (any order)
    injected: pd.DataFrame
    changes: pd.DataFrame
    decoys: pd.DataFrame
    rw_decoys: pd.DataFrame
    pop: pd.DataFrame  # read-week decoy population
    alters: pd.DataFrame  # sim.lineage.change_alters rows, real changes and all decoys
    stored_alters: pd.DataFrame  # sim/change_alters rows of the store
    lost: pd.DataFrame
    lost_rows: dict[Any, dict[str, list[dict[str, Any]]]]
    cycles: list[str]
    table: pd.DataFrame  # e3a.csv as `ft eval` writes it
    previous: dict[str, str | None]  # e3a.csv / e3a_decoys.csv text before this run (G0)
    seconds: dict[str, float]


def write_lineage(ctx: EvalContext, run: LineageRun) -> pd.DataFrame:
    """e3a_lineage.csv, e3a_lineage_cases.csv and e3a_readweek_decoys.csv (ADR-0022)."""
    cfg, ev = ctx.cfg, ctx.cfg.eval
    old = pd.concat(
        [run.scored.drop(columns=["value", "value_cf", "effect", "log_change"], errors="ignore"),
         run.scored_rw], ignore_index=True,
    )  # fmt: skip
    both = merge_arms(old, _order_like(run.scored_new, old))
    both = both.merge(
        pd.DataFrame(run.injected[["unit", "sku", "week", "c2", "effect"]]),
        on=["unit", "sku", "week", "c2"], how="left",
    )  # fmt: skip
    with_edge = sorted(set(run.alters["id"]))
    both["has_alters"] = both["change_id"].isin(with_edge)
    zero_price = (both["group"] == "price_change") & (both["effect"] == 0.0)
    lineage = lineage_table(
        both,
        ev,
        cfg,
        run,
        g0_rows(run, ctx.results_dir),
        zero_named=int(both.loc[zero_price, "top1_new"].astype(bool).sum()),
    )
    revs = run.decoys.loc[run.decoys["kind"] == "data_revision", "id"]
    lineage = lineage.assign(
        simulated=True, bootstrap_resamples=ev.bootstrap_resamples, ci_level=ev.ci_level,
        effect_threshold=ev.e3a_effect_threshold, lineage_epsilon=cfg.explain.lineage_epsilon,
        readweek_decoys=len(run.rw_decoys), readweek_population=len(run.pop),
        readweek_decoys_without_edge=int((~run.rw_decoys["id"].isin(with_edge)).sum()),
        revision_decoys_without_edge=int((~revs.isin(with_edge)).sum()),
        alters_edges=int((~run.alters["id"].str.startswith("decoy:")).sum()),
        **{f"seconds_{k}": round(v, 1) for k, v in run.seconds.items()},
    )  # fmt: skip
    ctx.results_dir.mkdir(parents=True, exist_ok=True)
    run.rw_decoys.to_csv(ctx.results_dir / "e3a_readweek_decoys.csv", index=False)
    both.to_csv(ctx.results_dir / "e3a_lineage_cases.csv", index=False)
    lineage.to_csv(ctx.results_dir / "e3a_lineage.csv", index=False)
    show = lineage.loc[lineage["section"] != "compare", ["section", "name", "value", "passed"]]
    ctx.console.print(show.to_string(index=False))
    return lineage
