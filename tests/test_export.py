"""WP8: single-file export (`ft export`), viewer JSON (`ft export-json`) and the static viewer.

- Export unit tests run on the tiny fixture graph (tests/fixtures/trail.py) in tmp folders.
- Built-store tests (FT_STORE, `built_store`) check JSON determinism, size and the goldens of
  queries/export/*.
- `store`-marked tests check the exported `.rl` (`exported_rl`: FT_EXPORT_RL or the committed
  store): size limit, read-only open, counts equal to the directory store, same viewer JSON.
"""

from __future__ import annotations

import functools
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
import relate

from forecasttrail.config import ROOT, ProjectConfig, get_config
from forecasttrail.graph import apply_schema, open_store, run_query
from forecasttrail.graph.build_record import clean_build_problems, fingerprint, write_build_record
from forecasttrail.graph.export import (
    ExportError,
    OverPcaTriggerError,
    export_store,
    store_counts,
    store_properties,
)
from forecasttrail.graph.property_audit import CypherRefs, audit, parse_drop_list, scan_cypher
from forecasttrail.graph.viewer_json import (
    FILES,
    build_viewer_data,
    dumps,
    pick_cold_launches,
    write_viewer_data,
)
from tests.fixtures.trail import write_fixture_store
from tests.goldens_track_d import compute_goldens, dump, golden_path

KINDS = {"Forecast", "Driver", "Source", "Change", "Override", "Planner", "Product"}
RELS = {"FOR", "REVISES", "DRIVEN_BY", "COMPUTED_FROM", "AFFECTS", "IN_SOURCE", "ADJUSTS", "MADE",
        "BASED_ON", "MOVED"}  # fmt: skip
FVA_COLUMNS = {"planner", "reason", "n", "mae_model", "mae_final", "fva"}  # plan §3 contract
SIMULATED_KINDS = {"Change", "Override", "Planner"}
HAS_CLI = shutil.which("relate") is not None


# ---------------------------------------------------------------- shape check (viewer contract)


def check_elements(elements: dict[str, Any]) -> None:
    assert set(elements) == {"nodes", "edges"}
    ids = [n["data"]["id"] for n in elements["nodes"]]
    assert len(ids) == len(set(ids))
    for n in elements["nodes"]:
        d = n["data"]
        assert d["kind"] in KINDS and d["name"]
        assert d["id"].startswith(d["kind"] + ":")
        if d["kind"] in SIMULATED_KINDS:
            assert isinstance(d["simulated"], bool)
    for e in elements["edges"]:
        d = e["data"]
        assert d["rel"] in RELS
        assert d["source"] in ids and d["target"] in ids


def check_viewer_docs(docs: dict[str, dict[str, Any]]) -> None:
    """The shape viewer/app.js relies on."""
    assert set(docs) == set(FILES)
    for doc in docs.values():
        assert doc["schema_version"] == 1 and "SIMULATED" in doc["simulated_note"]
    paths = docs["paths.json"]["paths"]
    assert paths and len({p["sku"] for p in paths}) == len(paths)
    for p in paths:
        assert {"sku", "description", "week", "c1", "c2", "explanation", "actuals"} <= set(p)
        check_elements(p["elements"])
        kinds = {n["data"]["kind"] for n in p["elements"]["nodes"]}
        rels = {e["data"]["rel"] for e in p["elements"]["edges"]}
        assert {"Forecast", "Driver", "Source", "Change", "Override", "Planner"} <= kinds
        assert {"DRIVEN_BY", "COMPUTED_FROM", "AFFECTS", "IN_SOURCE", "ADJUSTS", "MADE"} <= rels
        assert "REVISES" in rels
    rows = docs["fva.json"]["rows"]
    assert docs["fva.json"]["query"] == "fva/by_planner"
    assert rows and all(set(r) >= FVA_COLUMNS and "simulated" in r for r in rows)
    examples = docs["cold_start.json"]["examples"]
    assert examples
    for ex in examples:
        check_elements(ex["elements"])
        assert "BASED_ON" in {e["data"]["rel"] for e in ex["elements"]["edges"]}
        assert ex["curve"] and [c["horizon"] for c in ex["curve"]] == sorted(
            c["horizon"] for c in ex["curve"]
        )
    text = "".join(dumps(d) for d in docs.values())
    assert "desc_emb" not in text


# ---------------------------------------------------------------- export (fixture graph)


def _cfg_rooted_at(root: Path) -> ProjectConfig:
    cfg = get_config()
    paths = cfg.paths.model_copy(
        update={
            "working_store": root / "stores" / "planning",
            "tmp_stores": root / "stores" / "tmp",
            "committed_store": root / "stores" / "forecasttrail.rl",
        }
    )
    return cfg.model_copy(update={"paths": paths})


STEPS = ("fixture",)  # the clean-build record the fixture stores carry
_export = functools.partial(export_store, clean_build_steps=STEPS)


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, ProjectConfig, Path]:
    """(fake repo root, settings rooted there, clean-built directory store with the fixture)."""
    cfg = _cfg_rooted_at(tmp_path)
    src = write_fixture_store(cfg.paths.working_store)
    write_build_record(src, STEPS)
    return tmp_path, cfg, src


def _assert_rl_matches(dst: Path, src: Path) -> None:
    assert dst.is_file() and not dst.with_name(f"{dst.stem}.partial.rl").exists()
    conn = open_store(dst, read_only=True)
    conn.close()
    assert store_counts(dst) == store_counts(src)


@pytest.mark.skipif(not HAS_CLI, reason="Relate CLI not on PATH")
def test_export_clone_counts_match(repo: tuple[Path, ProjectConfig, Path]) -> None:
    root, cfg, src = repo
    res = _export(src, cfg.paths.committed_store, cfg=cfg, root=root)
    assert res.method == "clone" and res.size_bytes > 0
    _assert_rl_matches(cfg.paths.committed_store, src)
    assert res.counts["nodes"]["Forecast"] > 0


def test_export_fallback_rebuild(repo: tuple[Path, ProjectConfig, Path]) -> None:
    root, cfg, src = repo
    dst = cfg.paths.tmp_stores / "x.rl"
    res = _export(src, dst, cfg=cfg, root=root, relate_exe="", rebuild=write_fixture_store)
    assert res.method == "rebuild" and "Relate CLI not on PATH" in res.notes
    _assert_rl_matches(dst, src)


def test_export_falls_back_when_clone_fails(repo: tuple[Path, ProjectConfig, Path]) -> None:
    root, cfg, src = repo
    dst = cfg.paths.tmp_stores / "x.rl"
    res = _export(
        src, dst, cfg=cfg, root=root, relate_exe="/bin/false", rebuild=write_fixture_store
    )
    assert res.method == "rebuild" and "relate clone failed" in res.notes[0]
    _assert_rl_matches(dst, src)


def test_export_count_mismatch_keeps_destination(repo: tuple[Path, ProjectConfig, Path]) -> None:
    root, cfg, src = repo
    dst = cfg.paths.tmp_stores / "x.rl"
    _export(src, dst, cfg=cfg, root=root, relate_exe="", rebuild=write_fixture_store)
    before = dst.read_bytes()

    def partial_copy(target: Path) -> None:
        conn = open_store(target)
        apply_schema(conn, dims=8)
        conn.execute("CREATE (:Planner {name: 'only'})")
        conn.close()

    with pytest.raises(ExportError, match="counts differ"):
        _export(src, dst, cfg=cfg, root=root, relate_exe="", rebuild=partial_copy)
    assert dst.read_bytes() == before
    assert not dst.with_name("x.partial.rl").exists()


@pytest.mark.parametrize(
    ("limits", "error"),
    [({"max_mb": 1e-9}, "over the"), ({"pca_trigger_mb": 1e-9}, "PCA trigger")],
    ids=["over-limit", "over-pca-trigger"],
)
def test_export_size_limits_keep_destination(
    repo: tuple[Path, ProjectConfig, Path], limits: dict[str, float], error: str
) -> None:
    """Size limits are checked before the partial file replaces DEST: DEST stays as it was."""
    root, cfg, src = repo
    dst = cfg.paths.tmp_stores / "x.rl"
    _export(src, dst, cfg=cfg, root=root, relate_exe="", rebuild=write_fixture_store)
    before = dst.read_bytes()
    tight = cfg.model_copy(update={"export": cfg.export.model_copy(update=limits)})
    expected = OverPcaTriggerError if "pca_trigger_mb" in limits else ExportError
    with pytest.raises(expected, match=error):
        _export(src, dst, cfg=tight, root=root, relate_exe="", rebuild=write_fixture_store)
    assert dst.read_bytes() == before
    assert not dst.with_name("x.partial.rl").exists()


def test_schema_write_changes_the_fingerprint(repo: tuple[Path, ProjectConfig, Path]) -> None:
    """A schema-only write (e.g. CREATE INDEX) invalidates the clean-build record."""
    _, _, src = repo
    assert clean_build_problems(src, STEPS) == []
    conn = open_store(src)
    conn.execute("CREATE INDEX extra_idx IF NOT EXISTS FOR (p:Planner) ON (p.persona)")
    conn.close()
    assert clean_build_problems(src, STEPS) != []


def test_export_refuses_bad_destinations(repo: tuple[Path, ProjectConfig, Path]) -> None:
    root, cfg, src = repo
    with pytest.raises(ExportError, match=r"\.rl"):
        _export(src, cfg.paths.tmp_stores / "dir", cfg=cfg, root=root)
    with pytest.raises(ExportError, match="refusing"):
        _export(src, root / "elsewhere" / "x.rl", cfg=cfg, root=root)
    with pytest.raises(ExportError, match="no fallback"):
        _export(src, cfg.paths.tmp_stores / "y.rl", cfg=cfg, root=root, relate_exe="")
    with pytest.raises(ExportError, match="no directory store"):
        _export(root / "missing", cfg.paths.tmp_stores / "y.rl", cfg=cfg, root=root)


# ---------------------------------------------------------------- clean-build rule


def test_export_refuses_without_clean_build_record(tmp_path: Path) -> None:
    cfg = _cfg_rooted_at(tmp_path)
    src = write_fixture_store(cfg.paths.working_store)
    with pytest.raises(ExportError, match="no clean-build record"):
        _export(src, cfg.paths.committed_store, cfg=cfg, root=tmp_path)


def test_export_refuses_a_partial_build_record(repo: tuple[Path, ProjectConfig, Path]) -> None:
    root, cfg, src = repo
    write_build_record(src, ("base",))
    with pytest.raises(ExportError, match="recorded build ran steps"):
        _export(src, cfg.paths.committed_store, cfg=cfg, root=root)


def test_read_only_open_keeps_the_record_valid(repo: tuple[Path, ProjectConfig, Path]) -> None:
    _, _, src = repo
    before = fingerprint(src)
    conn = open_store(src, read_only=True)
    run_query(conn, "meta/counts")
    conn.close()
    assert fingerprint(src) == before


@pytest.mark.parametrize("writer", ["record_override", "writers_progress"])
def test_export_refuses_a_store_written_after_its_build(
    repo: tuple[Path, ProjectConfig, Path], writer: str
) -> None:
    """The agent's record_override and the two-writer demo workload invalidate the record."""
    root, cfg, src = repo
    conn = open_store(src)
    if writer == "record_override":
        rows = run_query(
            conn,
            "agent/record_override",
            {"sku": "85123A", "target_week": "2011-W32", "planner": "Olivia",
             "delta_pct": 0.1, "reason": "test"},
        )  # fmt: skip
        assert rows  # it did write
    else:
        run_query(conn, "agent/writers_progress", {"run": "t"})
    conn.close()
    with pytest.raises(ExportError, match="written after its clean build"):
        _export(src, cfg.paths.committed_store, cfg=cfg, root=root)
    assert not cfg.paths.committed_store.exists()


# ---------------------------------------------------------------- lean export (drop list)


@pytest.mark.skipif(not HAS_CLI, reason="Relate CLI not on PATH")
def test_lean_export_drops_only_the_configured_properties(
    repo: tuple[Path, ProjectConfig, Path],
) -> None:
    root, cfg, src = repo
    drop = parse_drop_list(cfg.export.drop_properties)
    before = store_properties(src)
    assert {(o, k) for _, o, k in before} >= set(drop)  # the fixture carries every dropped one
    res = _export(src, cfg.paths.committed_store, cfg=cfg, root=root, drop=drop)
    assert res.method == "clone"
    after = store_properties(cfg.paths.committed_store)
    assert after == {k: v for k, v in before.items() if (k[1], k[2]) not in set(drop)}
    assert store_counts(cfg.paths.committed_store) == store_counts(src)
    assert store_properties(src) == before  # the working store keeps everything
    assert not list(cfg.paths.committed_store.parent.glob("*partial*"))


def test_lean_export_refuses_a_referenced_property(repo: tuple[Path, ProjectConfig, Path]) -> None:
    root, cfg, src = repo
    with pytest.raises(ExportError, match=r"Forecast\.value is referenced"):
        _export(src, cfg.paths.committed_store, cfg=cfg, root=root, drop=[("Forecast", "value")])


def test_drop_list_is_unreferenced_on_the_fixture(fixture_graph: relate.Connection) -> None:
    items = {(i.owner, i.key): i for i in audit(fixture_graph, get_config().paths.queries_dir)}
    for prop in parse_drop_list(get_config().export.drop_properties):
        assert items[prop].status == "unreferenced", items[prop]
    assert items[("Product", "desc_emb")].status == "read"  # owner rule: embeddings stay
    assert items[("BOUGHT", "first_week")].status == "read"  # leakage rule L-a


def test_audit_resolves_variables_to_labels() -> None:
    refs = CypherRefs()
    q = (
        "UNWIND $rows AS r MATCH (p:Product {sku: r.sku})-[s:SOLD]->(w:Week) "
        "MERGE (x:Thing {id: r.id}) SET x.qty = r.qty "
        "WITH p, s, w MATCH (p)<-[:FOR]-(f) RETURN s.qty, w.iso, f.value"
    )
    scan_cypher(q, "q", refs)
    assert ("SOLD", "qty") in refs.reads and ("Product", "sku") in refs.reads
    assert ("Thing", "qty") in refs.writes and ("Thing", "id") in refs.writes
    assert ("Thing", "qty") not in refs.reads
    assert "value" in refs.unresolved  # f has no label: counts for every owner of "value"
    assert "sku" not in refs.unresolved  # r is an UNWIND row, not an entity


# ---------------------------------------------------------------- viewer JSON (fixture graph)


def test_viewer_json_on_fixture_graph(fixture_graph: relate.Connection, tmp_path: Path) -> None:
    cfg = get_config()
    docs = build_viewer_data(fixture_graph, cfg)
    check_viewer_docs(docs)
    a = write_viewer_data(docs, tmp_path / "a")
    b = write_viewer_data(build_viewer_data(fixture_graph, cfg), tmp_path / "b")
    assert [p.read_bytes() for p in a] == [p.read_bytes() for p in b]


def test_viewer_json_simulated_labels(fixture_graph: relate.Connection) -> None:
    docs = build_viewer_data(fixture_graph, get_config())
    nodes = [n["data"] for p in docs["paths.json"]["paths"] for n in p["elements"]["nodes"]]
    changes = [n for n in nodes if n["kind"] == "Change"]
    assert changes and all(n["simulated"] for n in changes)  # Change.injected = true


def test_viewer_json_shows_counterfactual_evidence(fixture_graph: relate.Connection) -> None:
    """ADR-0023: every change explain/change names is in the path's `evidence` with its stored
    effect (ratio = value / value_cf), drawn as a MOVED edge to its cycle's forecast."""
    docs = build_viewer_data(fixture_graph, get_config())
    shown = 0
    for p in docs["paths.json"]["paths"]:
        named = {c["description"] for r in p["explanation"] for c in r["changes"]}
        assert {e["description"] for e in p["evidence"]} == named
        moved = {e["data"]["source"]: e["data"] for e in p["elements"]["edges"]
                 if e["data"]["rel"] == "MOVED"}  # fmt: skip
        for e in p["evidence"]:
            if e["effect"] is None:
                assert f"Change:{e['change']}" not in moved
                continue
            assert e["ratio"] == pytest.approx(1 / (1 - e["effect"]), abs=1e-6)
            edge = moved[f"Change:{e['change']}"]
            assert edge["target"] == f"Forecast:{p['sku']}:{e['cycle']}:{p['week']}"
            assert edge["effect"] == e["effect"]
            shown += 1
    assert shown
    js = (ROOT / "viewer" / "app.js").read_text(encoding="utf-8")
    assert "p.evidence" in js and "no measurable effect" in js


# ---------------------------------------------------------------- viewer files


def test_viewer_page_loads_exported_files() -> None:
    html = (ROOT / "viewer" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "viewer" / "app.js").read_text(encoding="utf-8")
    assert 'src="vendor/cytoscape.min.js"' in html and 'src="app.js"' in html
    for name in FILES:
        assert f'"{name}"' in js


def test_viewer_labels_overrides_by_cycle(fixture_graph: relate.Connection) -> None:
    """An override from another cycle of the SKU/week carries its cycle in the JSON, is drawn on
    its own forecast, and the viewer code renders its label and 'not the displayed forecast'."""
    docs = build_viewer_data(fixture_graph, get_config())
    for p in docs["paths.json"]["paths"]:
        nodes = {n["data"]["id"]: n["data"] for n in p["elements"]["nodes"]}
        adjusts = {e["data"]["source"]: e["data"] for e in p["elements"]["edges"]
                   if e["data"]["rel"] == "ADJUSTS"}  # fmt: skip
        for o in p["overrides"]:
            assert o["label"].startswith(f"override from cycle {o['cycle']}")
            assert o["on_displayed_forecast"] == (o["forecast"] == p["forecast"])
            edge = adjusts[f"Override:{o['id']}"]
            assert edge["target"] == f"Forecast:{o['forecast']}"  # its own forecast
            assert nodes[edge["target"]]["cycle"] == o["cycle"]
            assert edge["other_cycle"] == (not o["on_displayed_forecast"])
            assert nodes[f"Override:{o['id']}"]["name"] == o["label"]
    js = (ROOT / "viewer" / "app.js").read_text(encoding="utf-8")
    assert "o.label" in js and "not the displayed forecast" in js and "other_cycle" in js


def test_viewer_works_offline() -> None:
    """No http(s) URL in the page; every local script, stylesheet and data file it loads exists."""
    viewer = ROOT / "viewer"
    html = (viewer / "index.html").read_text(encoding="utf-8")
    js = (viewer / "app.js").read_text(encoding="utf-8")
    assert not re.search(r"https?://", html)
    assert not re.search(r"https?://", js)
    local = re.findall(r'(?:src|href)="([^"]+)"', html)
    assert "vendor/cytoscape.min.js" in local and "style.css" in local
    data = [f"data/{name}" for name in FILES if f'"{name}"' in js]
    assert len(data) == len(FILES)
    for rel in [*local, *data]:
        assert (viewer / rel).is_file(), rel
    assert (
        (viewer / "vendor" / "cytoscape.LICENSE")
        .read_text(encoding="utf-8")
        .startswith("Copyright")
    )


def test_committed_viewer_data_shape() -> None:
    folder = get_config().paths.viewer_data
    if not all((folder / f).is_file() for f in FILES):
        pytest.skip(f"no viewer JSON in {folder} (run `make export-json`)")
    docs = {f: json.loads((folder / f).read_text(encoding="utf-8")) for f in FILES}
    check_viewer_docs(docs)
    total = sum((folder / f).stat().st_size for f in FILES)
    assert total < get_config().viewer.max_json_mb * 1024 * 1024


# ---------------------------------------------------------------- built store (FT_STORE)


def test_viewer_json_built_store_deterministic(built_store: relate.Connection) -> None:
    cfg = get_config()
    first = {k: dumps(v) for k, v in build_viewer_data(built_store, cfg).items()}
    second = {k: dumps(v) for k, v in build_viewer_data(built_store, cfg).items()}
    assert first == second
    check_viewer_docs({k: json.loads(v) for k, v in first.items()})
    assert sum(len(v.encode()) for v in first.values()) < cfg.viewer.max_json_mb * 1024 * 1024


def test_viewer_default_path_is_the_video_story(built_store: relate.Connection) -> None:
    """Default SKU: explain/change names a logged data revision, and a later cycle of the same
    SKU/week has an override, labeled with its own cycle and carrying its FVA."""
    doc = build_viewer_data(built_store, get_config())["paths.json"]
    path = doc["paths"][0]
    assert doc["default_sku"] == path["sku"]
    assert path["story"] == {"data_revision_explained": True, "later_override": True}
    later = [o for o in path["overrides"] if o["cycle"] > path["c2"]]
    assert later and all(not o["on_displayed_forecast"] for o in later)
    assert all(o["label"].startswith(f"override from cycle {o['cycle']}") for o in later)
    for o in later:  # FVA = |model - actual| - |final - actual| (rounded values in the JSON)
        fva = abs(o["model_value"] - o["actual"]) - abs(o["final_value"] - o["actual"])
        assert abs(o["fva"] - fva) < 1e-3


def test_viewer_json_fva_rows_come_from_the_query(built_store: relate.Connection) -> None:
    docs = build_viewer_data(built_store, get_config())
    rows = run_query(built_store, "fva/by_planner")
    got = [(r["planner"], r["reason"], r["n"]) for r in docs["fva.json"]["rows"]]
    assert got == [(r["planner"], r["reason"], r["n"]) for r in rows]
    assert all(r["simulated"] for r in docs["fva.json"]["rows"])


@pytest.mark.parametrize(
    "name", ["export_demo_candidates", "export_path", "export_cold_start_candidates"]
)
def test_export_query_goldens(built_store: relate.Connection, name: str) -> None:
    path = golden_path(name)
    assert path.is_file(), f"missing {path}: run `python -m tests.goldens_track_d`"
    assert dump(compute_goldens(built_store)[name]) == path.read_text(encoding="utf-8")


# ---------------------------------------------------------------- exported .rl (`store`)


@pytest.mark.store
def test_exported_store_size(exported_rl: Path) -> None:
    assert exported_rl.stat().st_size < get_config().export.max_mb * 1_000_000


@pytest.mark.store
def test_exported_store_counts_match_directory_store(exported_rl: Path) -> None:
    src = get_config().paths.working_store
    if not (src / "manifest.json").is_file():
        pytest.skip(f"no directory store at {src} to compare with")
    assert store_counts(exported_rl) == store_counts(src)


@pytest.mark.store
def test_exported_store_is_self_contained(exported_rl: Path) -> None:
    conn = open_store(exported_rl, read_only=True)
    try:
        keys = {(r["label"], r["key"]) for r in run_query(conn, "meta/node_property_types")}
    finally:
        conn.close()
    assert ("Product", "desc_emb") in keys  # owner rule 2026-12-05: embeddings stay in the .rl


@pytest.mark.store
def test_exported_store_gives_the_same_viewer_json(exported_rl: Path) -> None:
    src = get_config().paths.working_store
    if not (src / "manifest.json").is_file():
        pytest.skip(f"no directory store at {src} to compare with")
    cfg = get_config()
    out = {}
    for path in (exported_rl, src):
        conn = open_store(path, read_only=True)
        try:
            out[path] = {k: dumps(v) for k, v in build_viewer_data(conn, cfg).items()}
        finally:
            conn.close()
    assert out[exported_rl] == out[src]


# ---------------------------------------------------------------- cold-start export rule


def _launches(n: int) -> list[dict[str, Any]]:
    return [
        {"sku": f"S{i:03d}", "launch_week": f"2011-W{10 + i % 30:02d}", "total": 1000 - i}
        for i in range(n)
    ]


def test_pick_cold_launches_rule() -> None:
    """Every k-th launch by (launch_week, sku), k = ceil(n / target), keep SKUs first; the same
    picks for any input order (deterministic)."""
    rows = _launches(491)
    picks = pick_cold_launches(rows, 100, ["S490", "S007"])
    ordered = [r["sku"] for r in sorted(rows, key=lambda r: (r["launch_week"], r["sku"]))]
    k = 5  # ceil(491 / 100)
    assert picks[:2] == ["S490", "S007"]
    assert picks[2:] == [s for s in ordered[::k] if s not in ("S490", "S007")]
    assert 99 <= len(picks) <= 101
    assert pick_cold_launches(list(reversed(rows)), 100, ["S490", "S007"]) == picks
    assert pick_cold_launches(rows, 100, ["NOPE"]) == ordered[::k]  # unknown keep is ignored
    assert pick_cold_launches(rows[:40], 100, []) == sorted(
        (r["sku"] for r in rows[:40]), key=lambda s: (rows[int(s[1:])]["launch_week"], s)
    )  # fewer launches than the target: all of them


def test_pick_cold_launches_one_entry_per_sku() -> None:
    """A SKU listed twice (two launch weeks) is picked once, ordered by its earliest week."""
    rows = [{"sku": "B", "launch_week": "2011-W20"}, {"sku": "A", "launch_week": "2011-W15"},
            {"sku": "B", "launch_week": "2011-W10"}]  # fmt: skip
    assert pick_cold_launches(rows, 100, []) == ["B", "A"]
    assert pick_cold_launches(rows, 100, ["A"]) == ["A", "B"]


def test_candidate_limit_cap_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hitting [viewer] candidate_limit fails the export instead of truncating it."""
    from forecasttrail.graph import viewer_json  # noqa: PLC0415

    monkeypatch.setattr(viewer_json, "run_query", lambda conn, q, p: [{}] * p["limit"])
    with pytest.raises(viewer_json.ViewerExportError, match="candidate_limit"):
        viewer_json._all_rows(None, "export/demo_candidates", 3)  # type: ignore[arg-type]
    monkeypatch.setattr(viewer_json, "run_query", lambda conn, q, p: [{}] * (p["limit"] - 1))
    assert len(viewer_json._all_rows(None, "export/demo_candidates", 3)) == 2  # type: ignore[arg-type]


def test_pick_cold_launches_ignores_accuracy() -> None:
    """The rule reads sku and launch_week only: accuracy (or any other) columns change nothing."""
    rows = _launches(300)
    noisy = [{**r, "mape": (i * 37) % 11, "total": -r["total"], "wape": 1 / (i + 1)}
             for i, r in enumerate(rows)]  # fmt: skip
    assert pick_cold_launches(noisy, 100, ["S001"]) == pick_cold_launches(rows, 100, ["S001"])


def test_committed_cold_start_selection() -> None:
    """Committed viewer JSON: the default example and the [demo] launch are exported, first, and
    about [viewer] cold_start_target launches in total."""
    cfg = get_config()
    path = cfg.paths.viewer_data / "cold_start.json"
    if not path.is_file():
        pytest.skip("no committed viewer JSON")
    skus = [e["sku"] for e in json.loads(path.read_text(encoding="utf-8"))["examples"]]
    assert skus[0] == cfg.demo.cold_start_sku and len(set(skus)) == len(skus)
    assert cfg.viewer.cold_start_target - 1 <= len(skus) <= cfg.viewer.cold_start_target + 2
