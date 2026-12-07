"""Sections of eval/report.md rendered from eval/results/*.csv (no number is typed by hand).

`forecasttrail.steps.write_report` writes the file index and appends `sections(results_dir)`:
one section per experiment whose result CSV exists (E1, E2, E3a, FVA, E4).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import pandas as pd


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
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return out


def _e1(df: pd.DataFrame) -> list[str]:
    r0 = df.iloc[0]
    lines = [
        "## E1: is the model sound? (rolling-origin backtest)",
        "",
        f"{int(r0['n_cycles'])} cycles x {int(r0['n_skus'])} SKUs x horizons 1-4, refit per "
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
    return lines + _table(header, rows)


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


def _e3a(df: pd.DataFrame) -> list[str]:
    r0 = df.iloc[0]
    lines = [
        "## E3a: are explanations right? (Cypher-only explainer, SIMULATED ground truth)",
        "",
        "Ground truth: `data/ground_truth/changes.csv` (injected, simulated). Each change "
        "is scored on the transition into its cycle only (3 target weeks); the model bump "
        "on every SKU's W34 -> W35 pairs; organic = a seeded sample of revisions with no "
        "change booked for the SKU in the window, outside the bump window. "
        "Unit = change (bump: SKU; organic: pair). "
        f"{_level(r0)} CIs: bootstrap over units ({int(r0['bootstrap_resamples'])} resamples).",
        "",
    ]
    rows = []
    for _, r in df.iterrows():
        organic = r["group"] == "organic"
        unscoreable = r.get("n_unscoreable")
        rows.append(
            [
                str(r["group"]),
                str(int(r["n_units"])),
                str(int(r["n_pairs"])),
                "-" if organic else _ci(r, "top1"),
                "-" if organic else _ci(r, "top3"),
                "-" if organic else _ci(r, "via_expected"),
                _ci(r, "false_attribution") if organic else "-",
                _f(unscoreable, 0),
            ]
        )
    header = ["Group", "Units", "Pairs", "Top-1", "Top-3", "Via expected driver",
              "False attribution", "Unscoreable (first cycle)"]  # fmt: skip
    out = lines + _table(header, rows)
    org = df.loc[df["group"] == "organic"]
    if not org.empty and not pd.isna(org.iloc[0].get("false_attribution_upper_rule3")):
        n = int(org.iloc[0]["n_units"])
        bound = _f(org.iloc[0]["false_attribution_upper_rule3"], 4)
        out += ["", f"No organic pair got a cause; the bootstrap CI of a zero rate is degenerate, "
                    f"so the one-sided 95% upper bound is given by the rule of three: 3/{n} = "
                    f"{bound}."]  # fmt: skip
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
    rows = [
        [str(r["group_by"]), str(r["group"]), str(int(r["n"])), _f(r["mae_model"], 2),
         _f(r["mae_final"], 2), _ci(r, "fva", 2), _f(r["share_helped"], 2),
         str(r["note"]) if isinstance(r["note"], str) else ""]
        for _, r in df.iterrows()
    ]  # fmt: skip
    header = ["By", "Group (simulated)", "n", "MAE model", "MAE final", "FVA [CI]",
              "Share helped", "Note"]  # fmt: skip
    return lines + _table(header, rows)


def _e4(df: pd.DataFrame) -> list[str]:
    lines = [
        "## E4: do analogs beat simpler cold-start methods?",
        "",
        "Test launches only, weeks 1-8 (tuned on validation launches). "
        "CIs: bootstrap over launches.",
        "",
    ]
    rows = [
        [str(r["mode"]), str(r["method"]), str(int(r["n_launches"])), _ci(r, "wape"),
         _ci(r, "total_err")]
        for _, r in df.iterrows()
    ]  # fmt: skip
    return lines + _table(["Mode", "Method", "Launches", "WAPE", "8-week total error"], rows)


def _level(r: pd.Series) -> str:
    level = r.get("ci_level")
    return f"{float(level):.0%}" if level is not None and not pd.isna(level) else "95%"


RENDERERS: dict[str, Callable[[pd.DataFrame], list[str]]] = {
    "e1": _e1,
    "e2": _e2,
    "e3a": _e3a,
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
        try:
            out += ["", *render(df)]
        except KeyError as err:  # a CSV that is not this experiment's table (e.g. a test stub)
            out += ["", f"## {name}", "", f"(not rendered: column {err} missing)"]
    return out
