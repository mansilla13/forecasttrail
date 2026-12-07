"""WP8: single-file export (`ft export`), viewer JSON (`ft export-json`) and the static viewer.

- Export unit tests run on the tiny fixture graph (tests/fixtures/trail.py) in tmp folders.
- Built-store tests (FT_STORE, `built_store`) check JSON determinism, size and the goldens of
  queries/export/*.
- `store`-marked tests check the exported `.rl` (`exported_rl`: FT_EXPORT_RL or the committed
  store): size limit, read-only open, counts equal to the directory store, same viewer JSON.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
import relate

from forecasttrail.config import ROOT, ProjectConfig, get_config
from forecasttrail.graph import apply_schema, open_store, run_query
from forecasttrail.graph.export import ExportError, export_store, store_counts
from forecasttrail.graph.viewer_json import FILES, build_viewer_data, dumps, write_viewer_data
from tests.fixtures.trail import write_fixture_store
from tests.goldens_track_d import compute_goldens, dump, golden_path

KINDS = {"Forecast", "Driver", "Source", "Change", "Override", "Planner", "Product"}
RELS = {"FOR", "REVISES", "DRIVEN_BY", "COMPUTED_FROM", "AFFECTS", "IN_SOURCE", "ADJUSTS", "MADE",
        "BASED_ON"}  # fmt: skip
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


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, ProjectConfig, Path]:
    """(fake repo root, settings rooted there, directory store with the fixture graph)."""
    cfg = _cfg_rooted_at(tmp_path)
    src = write_fixture_store(cfg.paths.working_store)
    return tmp_path, cfg, src


def _assert_rl_matches(dst: Path, src: Path) -> None:
    assert dst.is_file() and not dst.with_name(f"{dst.stem}.partial.rl").exists()
    conn = open_store(dst, read_only=True)
    conn.close()
    assert store_counts(dst) == store_counts(src)


@pytest.mark.skipif(not HAS_CLI, reason="Relate CLI not on PATH")
def test_export_clone_counts_match(repo: tuple[Path, ProjectConfig, Path]) -> None:
    root, cfg, src = repo
    res = export_store(src, cfg.paths.committed_store, cfg=cfg, root=root)
    assert res.method == "clone" and res.size_bytes > 0
    _assert_rl_matches(cfg.paths.committed_store, src)
    assert res.counts["nodes"]["Forecast"] > 0


def test_export_fallback_rebuild(repo: tuple[Path, ProjectConfig, Path]) -> None:
    root, cfg, src = repo
    dst = cfg.paths.tmp_stores / "x.rl"
    res = export_store(src, dst, cfg=cfg, root=root, relate_exe="", rebuild=write_fixture_store)
    assert res.method == "rebuild" and "Relate CLI not on PATH" in res.notes
    _assert_rl_matches(dst, src)


def test_export_falls_back_when_clone_fails(repo: tuple[Path, ProjectConfig, Path]) -> None:
    root, cfg, src = repo
    dst = cfg.paths.tmp_stores / "x.rl"
    res = export_store(
        src, dst, cfg=cfg, root=root, relate_exe="/bin/false", rebuild=write_fixture_store
    )
    assert res.method == "rebuild" and "relate clone failed" in res.notes[0]
    _assert_rl_matches(dst, src)


def test_export_count_mismatch_keeps_destination(repo: tuple[Path, ProjectConfig, Path]) -> None:
    root, cfg, src = repo
    dst = cfg.paths.tmp_stores / "x.rl"
    export_store(src, dst, cfg=cfg, root=root, relate_exe="", rebuild=write_fixture_store)
    before = dst.read_bytes()

    def partial_copy(target: Path) -> None:
        conn = open_store(target)
        apply_schema(conn, dims=8)
        conn.execute("CREATE (:Planner {name: 'only'})")
        conn.close()

    with pytest.raises(ExportError, match="counts differ"):
        export_store(src, dst, cfg=cfg, root=root, relate_exe="", rebuild=partial_copy)
    assert dst.read_bytes() == before
    assert not dst.with_name("x.partial.rl").exists()


def test_export_refuses_bad_destinations(repo: tuple[Path, ProjectConfig, Path]) -> None:
    root, cfg, src = repo
    with pytest.raises(ExportError, match=r"\.rl"):
        export_store(src, cfg.paths.tmp_stores / "dir", cfg=cfg, root=root)
    with pytest.raises(ExportError, match="refusing"):
        export_store(src, root / "elsewhere" / "x.rl", cfg=cfg, root=root)
    with pytest.raises(ExportError, match="no fallback"):
        export_store(src, cfg.paths.tmp_stores / "y.rl", cfg=cfg, root=root, relate_exe="")
    with pytest.raises(ExportError, match="no directory store"):
        export_store(root / "missing", cfg.paths.tmp_stores / "y.rl", cfg=cfg, root=root)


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


# ---------------------------------------------------------------- viewer files


def test_viewer_page_loads_exported_files() -> None:
    html = (ROOT / "viewer" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "viewer" / "app.js").read_text(encoding="utf-8")
    assert re.search(r"cytoscape@\d+\.\d+\.\d+/dist/cytoscape\.min\.js", html)  # pinned
    assert 'src="app.js"' in html
    for name in FILES:
        assert f'"{name}"' in js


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
    assert exported_rl.stat().st_size < get_config().export.max_mb * 1024 * 1024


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
