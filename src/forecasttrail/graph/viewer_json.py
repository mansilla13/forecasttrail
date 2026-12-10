"""WP8: compact, deterministic JSON subgraphs for the static viewer (viewer/, Cytoscape.js).

Every value comes from the store through named queries (queries/export/*, plus existing queries
used by name: explain/change, explain/change_alters, explain/driver_reads, fva/by_planner,
sim/planners,
agent/product, agent/cold_start).
No embeddings are exported. Nodes and edges carry `simulated: true` when the graph marks them
SIMULATED (Change.injected, Override.simulated, Planner.simulated).

Files (all under settings.paths.viewer_data):
- paths.json       explained forecast changes, one entry per SKU (the viewer's SKU selector);
                   `evidence` = each named change once, with its stored counterfactual effect
                   (MOVED, ADR-0023: effect = (value - value_cf) / value, ratio = value /
                   value_cf), drawn as a MOVED edge to the forecast of the change's cycle, and
                   `drivers` = the explain/change rows naming it ({driver, factor,
                   reads_changed_weeks}: the change ALTERS a week the driver reads, ADR-0022;
                   null for base_value; readers first), as the explain_change tool groups them
                   `explanation` = the explain/change rows plus one "remaining stored drivers:
                   <names> (combined)" row ({..., combines}: the stored drivers no other row
                   lists), so the factors multiply to value(c2) / value(c1) (Forecast nodes)
- fva.json         fva/by_planner rows as stored (+ planner persona), no hand-typed numbers
- cold_start.json  cold-start launch curves with their BASED_ON analogs and actual sales
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import relate

from forecasttrail.analog.method import iso_week_plus
from forecasttrail.config import ProjectConfig
from forecasttrail.explain import (
    GroupedChange,
    change_descriptions,
    change_week_readers,
    complete_rows,
    effect_ratio,
    group_changes,
)
from forecasttrail.graph.queries import run_query

SCHEMA_VERSION = 1
FILES = ("paths.json", "fva.json", "cold_start.json")
SIMULATED_NOTE = (
    "Changes, planners and overrides are SIMULATED (injected for evaluation); forecasts, drivers "
    "and sales come from the model and {attribution}."
)  # {attribution} = settings.data.attribution (the dataset's name and licence)


class ViewerExportError(Exception):
    """The store lacks what the viewer needs (e.g. no explained change path)."""


def plain(value: Any, digits: int) -> Any:
    """JSON-safe, deterministic value: floats rounded, dates ISO, lists/dicts recursed."""
    if isinstance(value, float):
        rounded = round(value, digits)
        out: Any = 0.0 if rounded == 0 else rounded  # no "-0.0"
    elif isinstance(value, date | datetime):
        out = value.isoformat()
    elif isinstance(value, dict):
        out = {str(k): plain(v, digits) for k, v in value.items()}
    elif isinstance(value, list | tuple):
        out = [plain(v, digits) for v in value]
    elif value is None or isinstance(value, bool | int | str):
        out = value
    elif hasattr(value, "item"):  # numpy scalar
        out = plain(value.item(), digits)
    else:
        out = str(value)
    return out


def dumps(doc: dict[str, Any]) -> str:
    """Canonical JSON: sorted keys, no whitespace, UTF-8 text, trailing newline."""
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"


class _Graph:
    """Cytoscape elements, deduplicated by id, emitted sorted for byte-stable output."""

    def __init__(self, digits: int) -> None:
        self.digits = digits
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: dict[str, dict[str, Any]] = {}

    def node(self, kind: str, key: str, name: str, **props: Any) -> str:
        nid = f"{kind}:{key}"
        data = self.nodes.setdefault(nid, {"id": nid, "kind": kind, "name": name})
        data.update({k: plain(v, self.digits) for k, v in props.items()})
        return nid

    def edge(self, rel: str, source: str, target: str, **props: Any) -> None:
        eid = f"{rel}:{source}->{target}"
        data = {"id": eid, "rel": rel, "source": source, "target": target}
        data.update({k: plain(v, self.digits) for k, v in props.items()})
        self.edges[eid] = data

    def elements(self) -> dict[str, list[dict[str, Any]]]:
        return {
            "nodes": [{"data": self.nodes[k]} for k in sorted(self.nodes)],
            "edges": [{"data": self.edges[k]} for k in sorted(self.edges)],
        }


def _product(conn: relate.Connection, sku: str) -> dict[str, Any]:
    rows = run_query(conn, "agent/product", {"sku": sku})
    if not rows:
        raise ViewerExportError(f"no product {sku!r}")
    return rows[0]


def _actuals(conn: relate.Connection, sku: str, weeks: list[str], digits: int) -> list[Any]:
    rows = run_query(conn, "export/actuals", {"sku": sku, "week_ids": sorted(set(weeks))})
    return plain(rows, digits)


def explained_path(
    conn: relate.Connection, sku: str, week: str, c1: str, c2: str, *, digits: int
) -> dict[str, Any]:
    """One forecast's revision chain with drivers, sources, changes and overrides."""
    g = _Graph(digits)
    prod = _product(conn, sku)
    p_id = g.node("Product", sku, f"{sku} {prod['description']}", sku=sku)
    forecasts = run_query(conn, "export/path_forecasts", {"sku": sku, "week": week})
    if not forecasts:
        raise ViewerExportError(f"no statistical forecasts for {sku} / {week}")
    ids = {}
    for f in forecasts:
        ids[f["id"]] = g.node(
            "Forecast",
            f["id"],
            f"{f['cycle']}: {f['value']:.1f}",
            cycle=f["cycle"],
            horizon=f["horizon"],
            value=f["value"],
            p10=f["p10"],
            p90=f["p90"],
            model_version=f["model_version"],
            target_week=week,
            explained=f["cycle"] in (c1, c2),
        )
        g.edge("FOR", ids[f["id"]], p_id)
    for f in forecasts:
        if f["revises"] in ids:
            g.edge("REVISES", ids[f["id"]], ids[f["revises"]], delta=f["delta"])
    for d in run_query(conn, "export/path_drivers", {"sku": sku, "week": week}):
        d_id = g.node("Driver", d["driver"], d["driver"])
        g.edge(
            "DRIVEN_BY",
            ids[d["forecast"]],
            d_id,
            shap=d["shap"],
            rank=d["rank"],
            feature_value=d["feature_value"],
        )
        for src in sorted(d["sources"]):
            g.edge("COMPUTED_FROM", d_id, g.node("Source", src, src))
    params = {"sku": sku, "week": week, "c1": c1, "c2": c2}
    explanation = _explanation(conn, params, digits)
    readers = change_week_readers(conn, params)
    named = {g.item.description: g for g in group_changes(explanation, readers)}
    revisions: set[str] = set()  # descriptions of the logged data revisions in (c1, c2]
    evidence = []
    for ch in run_query(conn, "export/path_changes", {"sku": sku, "c1": c1, "c2": c2}):
        if ch["kind"] == "data_revision":
            revisions.add(ch["description"])
        grouped = named.get(ch["description"])
        effect = None if grouped is None else grouped.item.effect
        if grouped is not None:
            evidence.append(_evidence(ch, grouped, c2))
        ch_id = g.node(
            "Change",
            ch["id"],
            f"{ch['kind']} ({ch['cycle']})",
            change_kind=ch["kind"],
            cycle=ch["cycle"],
            magnitude=ch["magnitude"],
            description=ch["description"],
            simulated=bool(ch["injected"]),
        )
        g.edge("AFFECTS", ch_id, p_id)
        moved = ids.get(f"{sku}:{ch['cycle']}:{week}")
        if grouped is not None and effect is not None and moved is not None:
            g.node("Change", ch["id"], f"{ch['kind']} ({ch['cycle']})", effect=effect,
                   ratio=effect_ratio(effect))  # fmt: skip
            g.edge("MOVED", ch_id, moved, effect=effect, ratio=effect_ratio(effect))
        for src in sorted(ch["sources"]):
            g.edge("IN_SOURCE", ch_id, g.node("Source", src, src))
    actuals = _actuals(conn, sku, [week], digits)
    actual = sum(a["qty"] for a in actuals)  # FVA rule: a missing SOLD row counts as 0 units
    value_of = {f["id"]: f["value"] for f in forecasts}
    displayed = f"{sku}:{c2}:{week}"
    overrides = []
    for o in run_query(conn, "export/path_overrides", {"sku": sku, "week": week}):
        # An override is drawn on its own forecast (ADJUSTS), and its label always names its
        # cycle, so one from another cycle never reads as an override of the displayed forecast.
        on_displayed = o["forecast"] == displayed
        label = f"override from cycle {o['cycle']}: {o['delta_pct']:+.0%}"
        model = value_of[o["forecast"]]
        final = model * (1 + o["delta_pct"])
        fva = abs(model - actual) - abs(final - actual)  # > 0: the override helped
        o_id = g.node(
            "Override",
            o["id"],
            label,
            cycle=o["cycle"],
            delta_pct=o["delta_pct"],
            reason=o["reason"],
            forecast=o["forecast"],
            on_displayed_forecast=on_displayed,
            fva=fva,
            simulated=bool(o["simulated"]),
        )
        g.edge("ADJUSTS", o_id, ids[o["forecast"]], other_cycle=not on_displayed)
        pl_id = g.node(
            "Planner",
            o["planner"],
            o["planner"],
            persona=o["persona"],
            simulated=bool(o["planner_simulated"]),
        )
        g.edge("MADE", pl_id, o_id)
        overrides.append(
            {
                "id": o["id"],
                "label": label,
                "cycle": o["cycle"],
                "forecast": o["forecast"],
                "on_displayed_forecast": on_displayed,
                "planner": o["planner"],
                "reason": o["reason"],
                "delta_pct": o["delta_pct"],
                "model_value": model,
                "final_value": final,
                "actual": actual,
                "fva": fva,
                "simulated": bool(o["simulated"]),
            }
        )
    return {
        "sku": sku,
        "description": prod["description"],
        "week": week,
        "c1": c1,
        "c2": c2,
        "forecast": displayed,
        "explanation": plain(explanation, digits),
        "evidence": plain(sorted(evidence, key=lambda e: (e["cycle"], e["change"])), digits),
        "overrides": plain(sorted(overrides, key=lambda o: (o["cycle"], o["id"])), digits),
        "actuals": actuals,
        "story": story_flags(explanation, revisions, overrides, c2),
        "elements": g.elements(),
    }


def _explanation(
    conn: relate.Connection, params: dict[str, Any], digits: int
) -> list[dict[str, Any]]:
    """explain/change rows plus the "remaining stored drivers: ... (combined)" row (complete_rows:
    the factors multiply to value(c2) / value(c1)), in a byte-stable order."""
    explanation = []
    for row in complete_rows(conn, run_query(conn, "explain/change", params), params):
        # collect(DISTINCT ...) order is not defined: sort list columns
        explanation.append(
            {k: sorted(v, key=str) if isinstance(v, list) else v for k, v in row.items()}
        )
    explanation.sort(key=lambda r: json.dumps(plain(r, digits), sort_keys=True))
    return explanation


def _evidence(ch: dict[str, Any], grouped: GroupedChange, c2: str) -> dict[str, Any]:
    """A named change, once, with its counterfactual effect (ratio = value / value_cf, None =
    none) on the forecast of `effect_cycle` (the explained forecast only when that is c2) and the
    drivers that name it (readers of the changed weeks first, then by |log factor|)."""
    item = grouped.item
    effect = item.effect
    return {
        "change": ch["id"],
        "description": ch["description"],
        "kind": ch["kind"],
        "cycle": ch["cycle"],
        "drivers": [
            {"driver": r.driver, "factor": r.factor, "reads_changed_weeks": r.reads_changed_weeks}
            for r in grouped.reached_via
        ],
        "effect": effect,
        "ratio": effect_ratio(effect),
        "effect_cycle": item.effect_cycle,
        "on_displayed_forecast": item.effect_cycle == c2,
        "joint_with": item.joint_with,
        "simulated": bool(ch["injected"]),
    }


def story_flags(
    explanation: list[dict[str, Any]], revisions: set[str], overrides: list[dict[str, Any]], c2: str
) -> dict[str, bool]:
    """The video story: (a) explain/change names a logged data revision of this window, and (b) a
    later cycle of the same SKU/week has a planner override (its FVA is in `overrides`)."""
    named = {c for r in explanation for c in change_descriptions(r)}
    later_override = any(o["cycle"] > c2 for o in overrides)  # ISO week ids sort as dates
    return {"data_revision_explained": bool(named & revisions), "later_override": later_override}


def cold_start_example(conn: relate.Connection, sku: str, digits: int) -> dict[str, Any]:
    """A launch product's cold-start curve, its BASED_ON analogs and the actual launch sales."""
    g = _Graph(digits)
    prod = _product(conn, sku)
    p_id = g.node("Product", sku, f"{sku} {prod['description']}", sku=sku, launch=True)
    rows = run_query(conn, "agent/cold_start", {"sku": sku})
    if not rows:
        raise ViewerExportError(f"no cold-start forecasts for {sku}")
    curve = []
    for r in rows:
        fid = f"{sku}:{r['cycle']}:{r['target_week']}"
        f_id = g.node(
            "Forecast",
            fid,
            f"wk {r['horizon']}: {r['value']:.1f}",
            forecast_kind="cold_start",
            cycle=r["cycle"],
            target_week=r["target_week"],
            horizon=r["horizon"],
            value=r["value"],
            p10=r["p10"],
            p90=r["p90"],
        )
        g.edge("FOR", f_id, p_id)
        for a in sorted(r["analogs"], key=lambda a: (a["rank"], a["sku"])):
            a_id = g.node("Product", a["sku"], f"{a['sku']} {a['description']}", sku=a["sku"])
            g.edge("BASED_ON", f_id, a_id, weight=a["weight"], method=a["method"], rank=a["rank"])
        curve.append({k: r[k] for k in ("target_week", "horizon", "value", "p10", "p90")})
    launch_week = rows[0]["cycle"]
    weeks = [iso_week_plus(launch_week, i) for i in range(len(rows) + 1)]
    return {
        "sku": sku,
        "description": prod["description"],
        "launch_week": launch_week,
        "first_sale": plain(prod["first_sale"], digits),
        "curve": plain(curve, digits),
        "actuals": _actuals(conn, sku, weeks, digits),
        "elements": g.elements(),
    }


def _all_rows(conn: relate.Connection, query: str, limit: int) -> list[dict[str, Any]]:
    """Every row of a candidate query; `limit` is a safety cap, hitting it is an error."""
    rows = run_query(conn, query, {"limit": limit})
    if len(rows) >= limit:
        raise ViewerExportError(f"{query}: {len(rows)} rows hit [viewer] candidate_limit {limit}")
    return rows


def pick_cold_launches(launches: list[dict[str, Any]], target: int, keep: list[str]) -> list[str]:
    """Cold-start launches to export (fixed rule, never by accuracy): order the launches by
    (launch_week, sku), take every k-th from the first with k = ceil(n / target), and add the
    `keep` SKUs (video / demo picks). Reads only `sku` and `launch_week`; one entry per SKU
    (its earliest launch week). `keep` comes first, in
    its order (the first is the viewer's default example), then the k-th picks in rule order."""
    first_week: dict[str, str] = {}
    for r in launches:  # one entry per SKU (its earliest launch week)
        week = first_week.get(r["sku"])
        first_week[r["sku"]] = r["launch_week"] if week is None else min(week, r["launch_week"])
    ordered = sorted((week, sku) for sku, week in first_week.items())
    known = set(first_week)
    k = max(1, math.ceil(len(ordered) / target))
    first = [s for s in dict.fromkeys(keep) if s in known]
    return first + [sku for _, sku in ordered[::k] if sku not in first]


def fva_rows_with_cis(conn: relate.Connection, cfg: ProjectConfig) -> list[dict[str, Any]]:
    """fva/by_planner rows plus fva_lo, fva_hi and verdict, from the same function as the MCP
    fva_report (group_by="planner"), so the viewer and the tools show the same CI and verdict."""
    from forecasttrail.agent.tools import regroup_fva, with_fva_cis  # noqa: PLC0415 - imports graph

    rows = run_query(conn, "fva/by_planner")
    errors = pd.DataFrame(run_query(conn, "fva/override_errors"))
    cis = {
        r.group: r for r in with_fva_cis(regroup_fva(rows, "planner"), errors, "planner", cfg.eval)
    }
    out = []
    for row in rows:
        ci = cis[str(row["planner"])]
        if ci.n != int(row["n"]) or not math.isclose(ci.fva, float(row["fva"]), abs_tol=1e-9):
            raise ViewerExportError(f"one fva/by_planner row per planner expected: {row}")
        out.append({**row, "fva_lo": ci.fva_lo, "fva_hi": ci.fva_hi, "verdict": ci.verdict})
    return out


def build_viewer_data(
    conn: relate.Connection,
    cfg: ProjectConfig,
    *,
    skus: list[str] | None = None,
    cold_skus: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """File name -> JSON document. `skus` / `cold_skus` override the automatic picks."""
    v = cfg.viewer
    digits = v.float_digits
    # every SKU with an explained path (one path per SKU, best-ranked candidate)
    candidates = _all_rows(conn, "export/demo_candidates", v.candidate_limit)
    picks: list[dict[str, Any]] = []
    seen: set[str] = set()
    for c in candidates:  # one path per SKU, best-ranked first
        if c["sku"] in seen or (skus and c["sku"] not in skus):
            continue
        seen.add(c["sku"])
        picks.append(c)
    if skus and (missing := sorted(set(skus) - seen)):
        raise ViewerExportError(f"no explained change path for SKU(s) {missing}")
    if not picks:
        raise ViewerExportError("no forecast with an override and a logged change on its path")
    paths = [
        explained_path(conn, c["sku"], c["week"], c["c1"], c["c2"], digits=digits) for c in picks
    ]
    # paths whose explain/change rows name a source (the logged change is among the top drivers)
    # first: they read best in the demo; the stable sort keeps the candidate order otherwise
    paths.sort(key=lambda p: not any(r.get("source") for r in p["explanation"]))
    if not skus:  # the video story (both flags) first: it is the viewer's default selection
        paths.sort(key=lambda p: not all(p["story"].values()))

    planners = {p["name"]: p for p in run_query(conn, "sim/planners")}
    fva_rows = []
    for row in fva_rows_with_cis(conn, cfg):
        pl = planners.get(row.get("planner", ""), {})
        fva_rows.append(
            {"persona": pl.get("persona"), "simulated": bool(pl.get("simulated")), **row}
        )

    if not cold_skus:
        # the [demo] / video launch first (the viewer's default), then every k-th launch by
        # (launch_week, sku)
        launches = _all_rows(conn, "export/cold_start_candidates", v.candidate_limit)
        cold_skus = pick_cold_launches(launches, v.cold_start_target, [cfg.demo.cold_start_sku])
    if not cold_skus:
        raise ViewerExportError("no cold-start forecasts in the store (run the analogs step)")
    colds = [cold_start_example(conn, s, digits) for s in cold_skus]

    note = SIMULATED_NOTE.format(attribution=cfg.data.attribution)
    meta = {"schema_version": SCHEMA_VERSION, "simulated_note": note}
    return {
        "paths.json": {**meta, "default_sku": paths[0]["sku"], "paths": paths},
        "fva.json": {**meta, "query": "fva/by_planner", "rows": plain(fva_rows, digits)},
        "cold_start.json": {**meta, "examples": colds},
    }


def write_viewer_data(docs: dict[str, dict[str, Any]], out_dir: Path) -> dict[Path, int]:
    """Write each document canonically; returns path -> bytes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    sizes = {}
    for name in sorted(docs):
        text = dumps(docs[name])
        path = out_dir / name
        path.write_text(text, encoding="utf-8")
        sizes[path] = len(text.encode("utf-8"))
    return sizes
