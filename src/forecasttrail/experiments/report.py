"""Sections of eval/report.md rendered from eval/results/*.csv (no number is typed by hand).

`forecasttrail.steps.write_report` writes the file index and appends `sections(results_dir)`:
one section per experiment whose result CSV exists (E1, E2, E3a, FVA, E4).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
import pandas as pd

from forecasttrail.config import get_config
from forecasttrail.experiments.e3a_lineage import differing_pairs
from forecasttrail.forecast.features import ORIGIN, driver_reads


def _f(x: object, nd: int = 3) -> str:
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return "-"
    if isinstance(x, float):
        return f"{x:.{nd}f}"
    return str(x)


def _ci(r: pd.Series, name: str, nd: int = 3) -> str:
    return f"{_f(r[name], nd)} [{_f(r[f'{name}_lo'], nd)}, {_f(r[f'{name}_hi'], nd)}]"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    out += ["| " + " | ".join(c.replace("|", "\\|") for c in r) + " |" for r in rows]
    return out


def _e1(df: pd.DataFrame) -> list[str]:
    r0 = df.iloc[0]
    lines = [
        "## E1: is the model sound? (rolling-origin backtest)",
        "",
        f"{int(r0['n_cycles'])} cycles x {int(r0['n_skus'])} SKUs x horizons {_horizons(df)}, "
        "refit per "
        "cycle on data known at as_of. `lightgbm` = configured model on clean history; `deployed`"
        " = the graph's forecasts (SIMULATED revisions, price changes and model bump applied). "
        "WAPE and bias relative to actual units (missing week = 0); MASE scale = in-sample naive "
        f"error per SKU before the first cycle ({int(r0['mase_skus'])} SKUs with a scale). "
        f"{_level(r0)} CIs: bootstrap over SKUs ({int(r0['bootstrap_resamples'])} resamples). "
        "dWAPE = method - reference (paired; negative = more accurate).",
        "",
    ]
    rows = [
        [str(r["horizon"]), str(r["method"]), _ci(r, "wape"), _ci(r, "mase"), _ci(r, "bias"),
         _ci(r, "d_wape_vs_snaive"), _ci(r, "d_wape_vs_lightgbm")]
        for _, r in df.iterrows()
    ]  # fmt: skip
    header = ["Horizon", "Method", "WAPE", "MASE", "Bias", "dWAPE vs seasonal naive",
              "dWAPE vs lightgbm"]  # fmt: skip
    return lines + _table(header, rows) + _e1_coverage(df)


def _e1_coverage(df: pd.DataFrame) -> list[str]:
    """Measured p10-p90 coverage of the stored cycle forecasts (`deployed` rows), when present."""
    if "p10_p90_coverage" not in df.columns:
        return []
    dep = df.loc[(df["method"] == "deployed") & df["p10_p90_coverage"].notna()]
    if dep.empty:
        return []
    by_h = dep.set_index(dep["horizon"].astype(str))
    nominal = f"{float(by_h.loc['all', 'p10_p90_nominal']):.2f}"
    per_h = "; ".join(
        f"horizon {h}: {_ci(r, 'p10_p90_coverage')}" for h, r in by_h.iterrows() if h != "all"
    )
    return [
        "",
        f"p10-p90 coverage (nominal {nominal}): {_ci(by_h.loc['all'], 'p10_p90_coverage')}",
        "",
        "Measured on the `deployed` rows: the graph's stored split-conformal p10-p90 prediction "
        "intervals (ADR-0007) for actual sales; coverage = share of (cycle, SKU, target week) "
        "with p10 <= actual <= p90 (equality counts as covered). "
        f"{_level(by_h.loc['all'])} CI: the same bootstrap over SKUs as above. "
        f"By horizon: {per_h}.",
    ]


def _e2(df: pd.DataFrame) -> list[str]:
    r0 = df.iloc[0]
    lines = [
        f"## E2: does the graph improve the forecast? (ablation of `{r0['ablated']}`)",
        "",
        "Same backtest as E1 `lightgbm`, refit without the graph feature. dWAPE = WAPE(without) - "
        "WAPE(with); positive = the graph feature helps. "
        f"{_level(r0)} CI: block bootstrap, blocks = SKUs ({int(r0['bootstrap_resamples'])} "
        "resamples).",
        "",
    ]
    rows = [
        [str(r["horizon"]), str(int(r["n"])), _f(r["wape_with"], 4), _f(r["wape_without"], 4),
         _ci(r, "d_wape", 4)]
        for _, r in df.iterrows()
    ]  # fmt: skip
    return lines + _table(["Horizon", "n", "WAPE with", "WAPE without", "dWAPE [CI]"], rows)


def _e3a_rows(df: pd.DataFrame, cols: Sequence[str]) -> list[list[str]]:
    out = []
    for _, r in df.iterrows():
        row = [str(r["group"]), str(r["stratum"]), str(int(r["n_units"])), str(int(r["n_pairs"]))]
        for c in cols:
            if c == "median_abs_effect":
                row.append(_f(r.get(c), 3))
            elif c == "n_unscoreable":
                row.append(_f(r.get(c), 0))
            else:
                row.append(_ci(r, c))
        out.append(row)
    return out


def _e3a(df: pd.DataFrame) -> list[str]:
    r0 = df.iloc[0]
    level = _level(r0)
    thr = _f(float(r0["effect_threshold"]), 2)
    tw = int(r0["target_weeks_per_change"])
    raw = df.loc[df["section"] == "raw"]
    strat = df.loc[df["section"] == "stratified"]
    dec = df.loc[df["section"] == "decoys"]
    chk = df.loc[df["section"] == "check"]
    lines = [
        "## E3a: are explanations right? (Cypher-only explainer, SIMULATED ground truth)",
        "",
        "Ground truth: `data/ground_truth/changes.csv` (injected, simulated). Each change is "
        f"scored on the transition into its cycle only ({tw} target weeks forecast in both "
        f"cycles); the model bump on every SKU's {r0['bump_window']} pairs. Unit = change (bump: "
        f"SKU; decoy: decoy). {level} CIs: bootstrap over units "
        f"({int(r0['bootstrap_resamples'])} resamples). Protocol: ADR-0017, ADR-0020.",
        "",
        "What top-1 measures per kind: **data_revision**: source-level linkage (the revision is "
        "named when any driver computed from `sales_history` whose input moved is among the top "
        'drivers); "via expected driver" is the stricter check that it came through its '
        "WP4 expected driver. **price_change**: the price driver (the only `price_list` driver), "
        'so top-1 equals "via expected driver". **model_bump**: the `base_value` row.',
        "",
        "**By construction:** model-change detection is true by construction: explain/change "
        "always returns the `base_value` row, which carries every model Change that AFFECTS "
        "the SKU in the window (ADR-0016), so the model_bump rows measure the graph's linkage, "
        "not an inference.",
        "",
        "### Raw (round-1 table, unstratified)",
        "",
    ]
    out = lines + _table(
        ["Group", "Stratum", "Units", "Pairs", "Top-1", "Top-3", "Via expected driver",
           "Median abs effect", "Unscoreable (first cycle)"],
        _e3a_rows(raw, ["top1", "top3", "via_expected", "median_abs_effect", "n_unscoreable"]),
    )  # fmt: skip
    out += [
        "",
        f"### Stratified by counterfactual effect (|effect| > {thr} of the forecast)",
        "",
        "Effect = (forecast - counterfactual) / forecast: the cycle's model refit "
        f"(max |refit / stored - 1| = {float(r0['refit_max_rel_diff']):.1e} over "
        f"{int(r0['refit_cycles'])} cycles) predicting the rows with the change's features "
        "reset to their pre-change values (bump: pre-bump model settings). A unit appears in "
        "both strata when its pairs fall on both sides of the threshold.",
        "",
    ]
    out += _table(
        ["Group", "Stratum", "Units", "Pairs", "Top-1", "Top-3", "Via expected driver",
         "Median abs effect"],
        _e3a_rows(strat, ["top1", "top3", "via_expected", "median_abs_effect"]),
    )  # fmt: skip
    zero = r0.get("price_pairs_zero_effect")
    if zero is not None and not pd.isna(zero) and int(zero) > 0:
        out += [
            "",
            f"In {int(zero)} of {int(r0['price_pairs'])} price-change pairs "
            f"({int(r0['price_changes_zero_effect'])} changes) the change moved the price "
            "feature but not the forecast (counterfactual effect exactly 0: the price shift "
            "crossed no split threshold on those rows); the explainer still named the change as "
            "top-1 in "
            f"{int(r0['price_pairs_zero_effect_named'])} of them.",
        ]
    out += [
        "",
        "### False attribution on decoys",
        "",
        f"{int(r0['decoys_per_kind'])} seeded no-op logged changes per kind on SKUs whose "
        "forecast moved for other reasons (a +0% list-price change; a revision of one week "
        f"{int(r0['decoy_revision_offset'])} weeks before the cycle's last known week, outside "
        "every feature window), written only into a scratch copy of the store. False "
        "attribution at k = share of decoys named among the top-k causes. Decoys are never "
        "applied to any data (sales, prices and forecasts are untouched), so they are no-ops "
        "whatever the revision offset; the offset only matters for a future week-level "
        "lineage, which could then rule them out.",
        "",
    ]
    out += _table(
        ["Decoys", "Stratum", "Units", "Pairs", "False attribution top-1",
         "False attribution top-3"],
        _e3a_rows(dec, ["top1", "top3"]),
    )  # fmt: skip
    if not chk.empty:
        c = chk.iloc[0]
        bound = c.get("false_attribution_upper")
        upper = (
            f" (one-sided {level} upper bound -ln(1 - {_f(float(r0['ci_level']), 2)}) / n = "
            f"{_f(bound, 4)})"
            if bound is not None and not pd.isna(bound)
            else ""
        )
        out += [
            "",
            f"Implementation check (0 by construction, not an accuracy figure): "
            f"{int(c['n_units'])} sampled organic pairs got a cause in a share of "
            f"{_f(c['false_attribution'], 3)}{upper}; changes must AFFECT the SKU inside the "
            "window, which organic pairs never have.",
        ]
    return out


def _v(x: object) -> str:
    """A value cell of e3a_lineage.csv: integers without decimals, rates with 3."""
    try:
        f = float(str(x))
    except ValueError:
        return str(x)
    return str(int(f)) if f.is_integer() else f"{f:.3f}"


def _arms(r: pd.Series, m: str) -> list[str]:
    return [_ci(r, f"{m}_old"), _ci(r, f"{m}_new"), _ci(r, f"{m}_diff")]


def _last_week_readers() -> str:
    """The qty drivers that read the last known week L at every horizon (features.driver_reads):
    the drivers a read-week decoy's claimed week reaches."""
    names = [n for n, d in driver_reads(get_config().model).items()
             if n != "price" and d.read_anchor == ORIGIN and d.contains(0, 0)]  # fmt: skip
    return ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else "".join(names)


def _carriers(rows: pd.DataFrame) -> Counter[str]:
    counts: Counter[str] = Counter()
    for text in rows["pairs"]:
        if isinstance(text, str):
            counts.update(m.group(1) for m in re.finditer(r"\(([^()]*)\)(?:;|$)", text))
    return counts


def _lost_carriers(lost: pd.DataFrame) -> list[str]:
    """Lost material true positives counted by the old arm's carrying driver, parsed from the
    'pairs' text ('change week (driver)' per pair) of the 'lost' rows."""
    total = int(sum(int(float(v)) for v in lost["value"]))
    if total == 0:
        return []
    counts = _carriers(lost)
    by = ", ".join(f"{k} {v}" for k, v in counts.most_common())
    no_reader = lost.loc[lost["reason"].astype(str) == "no_reader"]
    n_nr = int(sum(int(float(v)) for v in no_reader["value"]))
    lead = (
        f"all {total} via drivers that do not read the changed weeks"
        if n_nr == total
        else f"{total} pairs ({n_nr} via drivers that do not read the changed weeks)"
    )
    lines = [f"Lost material true positives by the old arm's carrying driver: {lead} ({by})."]
    if n_nr:
        names = ", ".join(_carriers(no_reader))
        lines += [
            "",
            "*Interpretation (not a measured result):* tree-model interactions spread a "
            "change's SHAP effect into features that do not read the changed weeks (here "
            f"{names}), so source-level matching credited the change through them; week-level "
            "lineage does not.",
        ]
    return lines


def _bump_s2(df: pd.DataFrame, cases: pd.DataFrame | None) -> list[str]:
    """One line explaining the model_bump S2 mismatches from e3a_lineage_cases.csv."""
    if cases is None:
        return []
    diff = differing_pairs(cases, "model_bump")
    n_all = int((cases["group"] == "model_bump").sum())
    notes = df.loc[df["section"] == "note"].set_index("name")["value"]
    carry = [notes.get(f"model_bump pairs whose base_value row carries the bump ({a})")
             for a in ("old", "new")]  # fmt: skip
    parts = []
    for _, r in diff.iterrows():
        c1, c2 = str(r["c1"]), str(r["c2"])
        (y1, _), (y2, w2) = c1.split("-", 1), c2.split("-", 1)
        c2s = w2 if y1 == y2 else c2
        own = cases.loc[(cases["description"] == r["first_cause_old"])]
        who = "another change"
        if not own.empty:
            o = own.iloc[0]
            mine = "own " if str(o["sku"]) == str(r["sku"]) else ""
            who = f"the SKU's {mine}{str(o['change_id']).split(':')[1]} {o['kind']}"
        new = ("the new arm does not name it (the bump is its only cause), so the bump becomes "
               "top-1" if str(r["top1_new"]) == "True" and int(r["n_causes_new"]) == 1
               else f"the new arm ranks {r['first_driver_new']} first")  # fmt: skip
        parts.append(f"(SKU {r['sku']}, {c1} → {c2s}, target {r['week']}): the old arm ranked "
                     f"{who} first (via {r['first_driver_old']}); {new}")  # fmt: skip
    head = f"S2 model_bump: {len(diff)} of {n_all} model_bump pairs "
    head += "differ" if len(diff) != 1 else "differs"
    line = head + (" " + "; ".join(parts) if parts else "")
    if all(v is not None and not pd.isna(v) for v in carry):
        same = int(float(carry[0])) == int(float(carry[1]))
        line += "; the base_value row carries the bump in " + (
            f"{_v(carry[0])}/{n_all} pairs in both arms"
            if same
            else f"{_v(carry[0])}/{n_all} (old) and {_v(carry[1])}/{n_all} (new) pairs"
        )
    return ["", line + "."]


def _e3a_lineage(df: pd.DataFrame, cases: pd.DataFrame | None = None) -> list[str]:
    """E3a, both arms (ADR-0022): source-level explain/change (old) vs week-level
    explain/change_lineage (new) on the same pairs, paired difference new - old. `cases` is
    e3a_lineage_cases.csv (for the S2 model_bump explanation), when present."""
    r0 = df.iloc[0]
    level = _level(r0)
    cmp_ = df.loc[df["section"] == "compare"]
    lines = [
        "## E3a, week-level change lineage: old vs new (ADR-0022, SIMULATED ground truth)",
        "",
        "Both arms score the same pairs with the same seeds, decoys and counterfactual effects "
        "(ADR-0020 protocol). **old** = `explain/change` (source-level: a Change IN_SOURCE the "
        "driver's source); **new** = `explain/change_lineage` (the Change must also ALTER a week "
        "the driver reads for that forecast, and the driver's |delta shap| must exceed epsilon = "
        f"{_f(float(r0['lineage_epsilon']), 3)}). diff = new - old, paired: {level} CIs from the "
        f"same bootstrap resamples of units ({int(r0['bootstrap_resamples'])}). Pre-registered "
        "in ADR-0022 before any rescoring; nothing was tuned on these numbers.",
        "",
        "### Gates (a failure is an implementation bug)",
        "",
        "G1 (exactness of the read windows) is a test (`tests/test_lineage.py`), not a number. "
        "G3 is 0 **by construction**: an ADR-0020 revision decoy claims a week no feature reads "
        "and a +0% price decoy alters no week, so neither can match a read window. "
        "G0 compares the source-level arm's e3a.csv and e3a_decoys.csv, byte for byte, with the "
        "files that were in the results directory when `ft eval e3a` started (the committed "
        "files on a clean checkout); it does not compare with git, so a second run in the same "
        "directory checks only that the run reproduces the first.",
        "",
    ]
    gates = df.loc[df["section"].isin(["gate", "criterion"])]
    out = lines + _table(
        ["Check", "Value", "Passed"],
        [[str(r["name"]), _v(r["value"]), _f(r["passed"])] for _, r in gates.iterrows()],
    )
    crit = df.loc[df["section"] == "criterion"]
    failed = [str(r["name"]) for _, r in crit.iterrows() if str(r["passed"]) != "True"]
    out += [
        "",
        "Values: G0/G2/S2 count mismatches (0 = none), G3 is a rate, S1 a drop in top-1 share. "
        + (
            "**Failed criteria (ADR-0022 section 4: no retuning; the agent tool, viewer and "
            "`forecasttrail.explain` keep `explain/change`):** " + "; ".join(failed) + "."
            if failed
            else "All success criteria hold."
        ),
    ]
    if crit.loc[crit["name"].str.startswith("S2: model_bump"), "value"].astype(float).sum() > 0:
        out += _bump_s2(df, cases)
    sections = [
        ("raw", "Raw (unstratified)", ["top1", "top3", "via_expected"]),
        ("stratified", f"Stratified by counterfactual effect (|effect| > "
         f"{_f(float(r0['effect_threshold']), 2)})", ["top1", "top3", "via_expected"]),
        ("decoys", "False attribution on ADR-0020 decoys (by construction 0 in the new arm)",
         ["top1", "top3"]),
        ("readweek", "Read-week decoys (diagnostic, no threshold)", ["top1", "top3"]),
        ("check", "Organic check (0 by construction in both arms)", ["false_attribution"]),
    ]  # fmt: skip
    names = {"top1": "Top-1", "top3": "Top-3", "via_expected": "Via expected driver",
             "false_attribution": "False attribution"}  # fmt: skip
    for key, title, metrics in sections:
        sub = cmp_.loc[cmp_["table"] == key]
        if sub.empty:
            continue
        header = ["Group", "Stratum", "Units", "Pairs"]
        for m in metrics:
            header += [f"{names[m]} old", f"{names[m]} new", f"{names[m]} diff"]
        rows = [[str(r["group"]), str(r["stratum"]), str(int(r["n_units"])),
                 str(int(r["n_pairs"])), *[c for m in metrics for c in _arms(r, m)]]
                for _, r in sub.iterrows()]  # fmt: skip
        out += ["", f"### {title}", ""]
        if key == "readweek":
            out += [
                f"{int(r0['readweek_decoys'])} seeded `data_revision` decoys (of "
                f"{int(r0['readweek_population'])} eligible SKU x cycle transitions with no real "
                "change, a read driver with |delta shap| > epsilon and units > 0 in the claimed "
                f"week) claim the last known week of their cycle, which {_last_week_readers()} "
                "read. They are never applied to any data. Lineage can only check that "
                "a logged change claims a week a moving driver reads, not that the data really "
                "changed: explanations are only as reliable as the change log. "
                f"{int(r0['readweek_decoys_without_edge'])} of them got no ALTERS edge (delta "
                "rounds to 0).",
                "",
            ]
        if key == "decoys":
            out += [
                f"{int(r0['revision_decoys_without_edge'])} revision decoys got no ALTERS edge "
                "(their week sold 0 units); +0% price decoys get none by construction.",
                "",
            ]
        out += _table(header, rows)
    lost = df.loc[df["section"] == "lost"]
    out += [
        "",
        "### Material true positives lost by the new arm, by reason",
        "",
        "Pairs with |effect| above the threshold that the old arm named top-1 and the new arm "
        "does not.",
        "",
    ]
    out += _table(
        ["Kind and reason", "Pairs", "Changes", "Pairs (change, week)"],
        [[str(r["name"]), _v(r["value"]), _f(r.get("units"), 0),
          str(r["pairs"]) if isinstance(r.get("pairs"), str) else ""]
         for _, r in lost.iterrows()],
    )  # fmt: skip
    carriers = _lost_carriers(lost) if not lost.empty else []
    out += ["", *carriers] if carriers else []
    notes = df.loc[df["section"] == "note"]
    out += [""] + [f"- {r['name']}: {_v(r['value'])}" for _, r in notes.iterrows()]
    out += [
        f"- ALTERS edges of real changes: {int(r0['alters_edges'])}",
        f"- Run time: old explain {_f(float(r0['seconds_explain_old']), 1)} s, new explain "
        f"{_f(float(r0['seconds_explain_new']), 1)} s, ALTERS diff "
        f"{_f(float(r0['seconds_alters']), 1)} s, decoy scratch stores "
        f"{_f(float(r0['seconds_decoys']), 1)} s",
    ]
    return out


def _fva(df: pd.DataFrame) -> list[str]:
    lines = [
        "## FVA: do overrides help? (SIMULATED planner personas)",
        "",
        "From `fva/by_planner` on the store (a target week without SOLD = 0 units, all overrides "
        "scored). FVA = MAE(model) - MAE(model x (1 + delta_pct)); positive = the override helped. "
        "CI: bootstrap over the overrides of each group.",
        "",
    ]
    informed = sorted({str(r["planners"]) for _, r in df.iterrows()
                       if isinstance(r["note"], str) and len(r["note"]) > 0})  # fmt: skip
    if informed:
        lines += [
            f"**By construction:** the FVA of {', '.join(informed)} is positive by construction: "
            "the persona reads the realized actuals before it overrides (ADR-0008, ADR-0011).",
            "",
        ]
    rows = [
        [str(r["group_by"]), str(r["group"]), str(int(r["n"])), _f(r["mae_model"], 2),
         _f(r["mae_final"], 2), _ci(r, "fva", 2), _f(r["share_helped"], 2),
         str(r["note"]) if isinstance(r["note"], str) else ""]
        for _, r in df.iterrows()
    ]  # fmt: skip
    header = ["By", "Group (simulated)", "n", "MAE model", "MAE final", "FVA [CI]",
              "Share helped", "Note"]  # fmt: skip
    return lines + _table(header, rows)


def _day0_beats_vector_knn(main: pd.DataFrame) -> bool:
    """True if the day-0 paired difference vector_knn - analog in WAPE has a CI above 0 (the
    analog is more accurate); False if the row or the columns are missing."""
    col = "wape_minus_analog_lo"
    if col not in main.columns:
        return False
    sel = (main["mode"] == "day0") & (main["method"] == "vector_knn")
    lo = main.loc[sel, col].to_numpy(dtype=float)
    return lo.size > 0 and not np.isnan(lo[0]) and float(lo[0]) > 0.0


def _e4_paired(main: pd.DataFrame) -> list[str]:
    """Paired differences against the analog method (baseline - analog; positive = the analog
    is more accurate), weeks 2-8 WAPE and the analog's p10-p90 coverage, when e4.csv has them."""
    cols = ("wape_minus_analog", "total_err_minus_analog", "wape_w2_8", "p10_p90_coverage")
    if not all(c in main.columns for c in cols):
        return []
    rows: list[list[str]] = []
    for _, r in main.iterrows():
        is_analog = str(r["method"]) == "analog"
        cov = r["p10_p90_coverage"]
        rows.append(
            [
                str(r["mode"]),
                str(r["method"]),
                _ci(r, "wape_w2_8"),
                "-" if is_analog else _ci(r, "wape_minus_analog"),
                "-" if is_analog else _ci(r, "total_err_minus_analog"),
                "-"
                if is_analog or "wape_w2_8_minus_analog" not in main.columns
                else _ci(r, "wape_w2_8_minus_analog"),
                "-" if not isinstance(cov, float) or np.isnan(cov) else _f(cov, 2),
            ]
        )
    header = [
        "Mode",
        "Method",
        "Weeks 2-8 WAPE",
        "WAPE minus analog",
        "8-week total error minus analog",
        "Weeks 2-8 WAPE minus analog",
        "p10-p90 coverage (nominal 0.80)",
    ]
    return [
        "",
        "Paired differences: baseline minus analog on the same launches (same bootstrap "
        "resamples; positive = the analog is more accurate). Coverage: share of test "
        "launch-weeks whose actual falls inside the analog's p10-p90 band.",
        "",
        *_table(header, rows),
    ]


def _e4(df: pd.DataFrame) -> list[str]:
    sens_method = "analog_themes_forced"  # ADR-0005 sensitivity row (method unchanged)
    main = df.loc[df["method"] != sens_method]
    sens = df[df["method"] == sens_method]
    r0 = main.iloc[0]
    lines = [
        "## E4: do analogs beat simpler cold-start methods?",
        "",
        f"Test launches only, weeks {r0['scored_weeks']} (tuned on validation launches). "
        "CIs: bootstrap over launches.",
        "",
    ]
    rows = [
        [str(r["mode"]), str(r["method"]), str(int(r["n_launches"])), _ci(r, "wape"),
         _ci(r, "total_err")]
        for _, r in main.iterrows()
    ]  # fmt: skip
    lines += _table(["Mode", "Method", "Launches", "WAPE", "8-week total error"], rows)
    lines += _e4_paired(main)
    if "w_theme" not in df.columns:
        return lines
    lines += [
        "",
        f"Tuned on {r0['tuned_on']}: day 0 w_theme = {_f(r0['w_theme'], 3)}, "
        f"w_price = {_f(r0['w_price'], 3)}, k = {int(r0['k'])}; vector-only kNN "
        f"k = {int(r0['k_vector'])}; week 1 mix = {_f(r0['mix'], 2)}, "
        f"k = {int(r0['k_week1'])}, shrink = {_f(r0['shrink'], 2)} (ADR-0005, ADR-0010).",
        "",
    ]
    if (
        float(r0["w_theme"]) == 0.0
        and int(r0["k"]) == int(r0["k_vector"])
        and float(r0["w_price"]) > 0.0
    ):
        lines += [
            "**Decomposition.** With these values fixed, day-0 analogs and vector-only kNN "
            "differ only by the launch-price penalty, which changes both which "
            f"{int(r0['k'])} analogs are chosen and their weights. The theme (graph) bonus got "
            "zero weight in validation tuning, and the week-1 shrink applies to week 1 only."
            + (
                " So the day-0 gain over vector-only kNN comes entirely from the price penalty, "
                "a product property, not a graph relationship."
                if _day0_beats_vector_knn(main)
                else ""
            ),
            "",
        ]
    if float(r0["mix"]) == 0.0:
        lines += [
            "**Negative finding.** Week-1 early-customer overlap (customer graph, design doc "
            "query 4) added nothing once the week-1 level is rescaled: its tuned weight mix is "
            f"{_f(r0['mix'], 2)}. Query 4 is kept as an explored option, not a demo feature.",
            "",
        ]
    if not sens.empty:
        s = sens.iloc[0]
        lines += [
            f"**{s['label']}.** Themes forced on: day 0 with w_theme = "
            f"{_f(s['w_theme_forced'], 3)} (smallest nonzero value of the tuning grid), every "
            f"other tuned value fixed, no retuning; test launches only, weeks {s['scored_weeks']}."
            " Differences are this row minus the reference, paired bootstrap over launches "
            "(same resamples as the table above; negative = more accurate).",
            "",
        ]
        srows = [
            [str(s["mode"]), str(s["method"]), str(int(s["n_launches"])), _ci(s, m),
             _ci(s, f"{m}_minus_analog"), _ci(s, f"{m}_minus_vector_knn")]
            for m in ("wape", "total_err")
        ]  # fmt: skip
        for row, name in zip(srows, ("WAPE", "8-week total error"), strict=True):
            row.insert(3, name)
        lines += _table(["Mode", "Row", "Launches", "Metric", "Value", "minus full method",
                         "minus vector-only kNN"], srows)  # fmt: skip
    return lines


def _level(r: pd.Series) -> str:
    level = r.get("ci_level")
    return f"{float(level):.0%}" if level is not None and not pd.isna(level) else "Percentile"


def _horizons(df: pd.DataFrame) -> str:
    hs = sorted(int(h) for h in df["horizon"].astype(str) if h.isdigit())
    return f"{hs[0]}-{hs[-1]}" if hs else "-"


# Extra result CSVs a renderer reads (keyword argument -> file stem), when present.
COMPANIONS: dict[str, dict[str, str]] = {"e3a_lineage": {"cases": "e3a_lineage_cases"}}

RENDERERS: dict[str, Callable[..., list[str]]] = {
    "e1": _e1,
    "e2": _e2,
    "e3a": _e3a,
    "e3a_lineage": _e3a_lineage,
    "fva": _fva,
    "e4": _e4,
}


def sections(results_dir: Path) -> list[str]:
    """Markdown lines for every experiment with a result CSV, in RENDERERS order."""
    out: list[str] = []
    for name, render in RENDERERS.items():
        path = results_dir / f"{name}.csv"
        if not path.is_file():
            continue
        df = pd.read_csv(path)
        if df.empty:
            continue
        extra = {k: pd.read_csv(results_dir / f"{stem}.csv")
                 for k, stem in COMPANIONS.get(name, {}).items()
                 if (results_dir / f"{stem}.csv").is_file()}  # fmt: skip
        try:
            out += ["", *render(df, **extra)]
        except KeyError as err:  # a CSV that is not this experiment's table (e.g. a test stub)
            out += ["", f"## {name}", "", f"(not rendered: column {err} missing)"]
    return out
