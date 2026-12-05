"""WP2 base graph: load queries, counts, DATE storage, leakage properties, idempotence, day-0.

Store-level tests run twice: on a small fixture store built from a parquet slice (always, CI)
and on the real store from `ft build --step base` (skipped when it does not exist).
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
import relate

from forecasttrail.config import ProjectConfig, get_config, get_themes
from forecasttrail.graph import RetryStats, apply_schema, open_store, run_query
from forecasttrail.graph import build as build_mod
from forecasttrail.graph.build import (
    BaseFrames,
    Counts,
    StoreExistsError,
    build_base,
    expected_counts,
    prepare_store_path,
    slice_frames,
    store_counts,
    theme_coverage,
    theme_matches,
    wipe_allowed,
)
from forecasttrail.graph.checks import (
    DATE_PROPERTIES,
    DATE_TYPE,
    non_date_temporals,
    temporal_properties,
)
from tests.conftest import FIXTURE_DIMS, fixture_skus, hash_embed

GOLDEN = get_config().paths.queries_dir / "golden" / "base_counts.json"
LOAD_DIR = get_config().paths.queries_dir / "load"


@pytest.fixture(params=["fixture", "built"])
def store(request: pytest.FixtureRequest) -> relate.Connection:
    name = "fixture_store" if request.param == "fixture" else "built_store"
    return request.getfixturevalue(name)


@pytest.fixture
def store_frames(request: pytest.FixtureRequest, store: relate.Connection) -> BaseFrames:
    """The frames the parametrized `store` was built from."""
    kind = request.node.callspec.params["store"]
    return request.getfixturevalue("fixture_frames" if kind == "fixture" else "full_frames")


def _one(conn: relate.Connection, cypher: str, params: dict[str, Any] | None = None) -> Any:
    rows = conn.execute(cypher, params or {}).fetchall()
    return next(iter(rows[0].values()))


# ---------------------------------------------------------------- pure functions


def test_theme_matches_whole_words_only() -> None:
    themes = {"HEART": ["HEART", "HEARTS"], "BAG": ["BAG"], "LIGHT": ["LIGHT"]}
    products = pd.DataFrame(
        {
            "sku": ["a", "b", "c", "d"],
            "description": [
                "WHITE HANGING HEART T-LIGHT HOLDER",
                "HEARTHSTONE BAGUETTE",
                "",
                "3 HEARTS BAG",
            ],
        }
    )
    got = theme_matches(products, themes)
    assert list(got.itertuples(index=False, name=None)) == [
        ("a", "HEART"),
        ("a", "LIGHT"),
        ("d", "BAG"),
        ("d", "HEART"),
    ]
    assert theme_coverage(products, themes) == 0.5


def test_curated_themes_config() -> None:
    themes = get_themes()
    assert 35 <= len(themes) <= 45
    for name in ("CHRISTMAS", "HEART", "BAG", "CANDLE", "VINTAGE"):
        assert name in themes
    for words in themes.values():
        assert words and all(re.fullmatch(r"[A-Z0-9]+", w) for w in words)


def test_golden_counts_match_parquet(full_frames: BaseFrames) -> None:
    """queries/golden/base_counts.json is what the WP1 parquet implies (no store needed)."""
    assert expected_counts(full_frames, get_themes()) == json.loads(GOLDEN.read_text())


# ---------------------------------------------------------------- load query rules


@pytest.mark.parametrize("path", sorted(LOAD_DIR.glob("*.cypher")), ids=lambda p: p.stem)
def test_load_queries_merge_never_create(path: Path) -> None:
    code = "\n".join(ln for ln in path.read_text().splitlines() if not ln.lstrip().startswith("//"))
    assert "UNWIND $rows" in code
    assert re.search(r"\bMERGE\b", code) or "SET p.desc_emb" in code
    assert not re.search(r"\bCREATE\b", code, flags=re.IGNORECASE)


def test_vector_index_declares_leakage_filters() -> None:
    """L-b: the product_desc index declares the properties the day-0 SEARCH filters on."""
    schema = (get_config().paths.queries_dir / "schema" / "schema.cypher").read_text()
    assert "WITH [p.first_sale, p.launch_price, p.curve_complete]" in schema


# ---------------------------------------------------------------- store contents


def _base_only(counts: Counts, like: Counts) -> Counts:
    """Restrict store counts to the labels/types in `like` (the base layer): later build steps
    (cycles, simulation, analogs) add their own labels and types to the same store."""
    return {
        part: {k: counts[part].get(k, 0) for k in like[part]} for part in ("nodes", "relationships")
    }


def test_store_counts_match_parquet(store: relate.Connection, store_frames: BaseFrames) -> None:
    expected = expected_counts(store_frames, get_themes())
    assert _base_only(store_counts(store), expected) == expected


def test_built_store_matches_golden(built_store: relate.Connection) -> None:
    golden = json.loads(GOLDEN.read_text())
    assert _base_only(store_counts(built_store), golden) == golden


def test_every_date_property_is_date(store: relate.Connection) -> None:
    """Every temporal property in the graph is a Cypher DATE (none LOCAL DATETIME)."""
    assert non_date_temporals(store) == []
    found = {(p.owner, p.key): p for p in temporal_properties(store)}
    for label, key in DATE_PROPERTIES:
        n_label = _one(
            store, "MATCH (n) WHERE $label IN labels(n) RETURN count(n)", {"label": label}
        )
        if n_label == 0:
            continue  # label not built yet (e.g. Cycle in a base-only store)
        assert (label, key) in found, f"{label}.{key} missing"
        prop = found[(label, key)]
        assert prop.value_type == DATE_TYPE
        assert prop.n == n_label


def test_date_check_catches_local_datetime(mem: relate.Connection) -> None:
    mem.execute(
        "CREATE (:Product {sku: 'x', first_sale: $ts}), (:Week {iso: 'w', start: date($d)})",
        {"ts": pd.Timestamp("2011-01-03").to_pydatetime(), "d": date(2011, 1, 3)},
    )
    bad = non_date_temporals(mem)
    assert [(p.owner, p.key, p.value_type) for p in bad] == [
        ("Product", "first_sale", "LOCAL DATETIME NOT NULL")
    ]


def test_every_product_has_required_properties(store: relate.Connection) -> None:
    """first_sale, curve_complete, price_band, desc_emb, launch_price > 0 (L-b) on every Product."""
    missing = _one(
        store,
        "MATCH (p:Product) WHERE p.first_sale IS NULL OR p.curve_complete IS NULL "
        "OR p.price_band IS NULL OR p.desc_emb IS NULL OR p.is_launch IS NULL "
        "OR p.launch_price IS NULL OR p.launch_price <= 0 RETURN count(p)",
    )
    assert missing == 0
    assert (
        _one(
            store,
            "MATCH (p:Product) WHERE p.curve_complete <> p.first_sale + duration({weeks: 8}) RETURN count(p)",
        )
        == 0
    )


def test_is_launch_matches_launch_set(store: relate.Connection, store_frames: BaseFrames) -> None:
    rows = store.execute("MATCH (p:Product) WHERE p.is_launch RETURN p.sku AS sku").fetchall()
    assert {r["sku"] for r in rows} == set(store_frames.launch_set["sku"].astype(str))


def test_every_bought_has_first_week(store: relate.Connection) -> None:
    """Leakage rule L-a: no BOUGHT edge without first_week (ISO week id)."""
    assert _one(store, "MATCH ()-[b:BOUGHT]->() WHERE b.first_week IS NULL RETURN count(b)") == 0
    bad = _one(
        store,
        "MATCH ()-[b:BOUGHT]->() WHERE NOT b.first_week =~ '[0-9]{4}-W[0-9]{2}' RETURN count(b)",
    )
    assert bad == 0


def test_sold_only_positive_qty(store: relate.Connection) -> None:
    assert _one(store, "MATCH ()-[s:SOLD]->() WHERE s.qty <= 0 RETURN count(s)") == 0


def test_day0_returns_analogs_for_real_launches(
    store: relate.Connection, store_frames: BaseFrames
) -> None:
    """analog/day0 with $launch as datetime.date returns analogs, all with curve_complete <= launch."""
    cfg = get_config()
    launches = store_frames.launch_set
    sample = launches.loc[launches["split"] == "test"].sort_values(by="sku").head(5)
    assert len(sample) == 5
    for sku, first_sale in zip(sample["sku"].astype(str), sample["first_sale"], strict=True):
        launch = first_sale.date()
        assert type(launch) is date
        rows = run_query(
            store,
            "analog/day0",
            {
                "new": sku,
                "launch": launch,
                "k": cfg.analog.k,
                "w_theme": cfg.analog.w_theme,
                "w_price": cfg.analog.w_price,
            },
        )
        assert rows, f"day0 returned no analogs for {sku} launched {launch}"
        assert sku not in {r["sku"] for r in rows}
        complete = store.execute(
            "UNWIND $skus AS s MATCH (p:Product {sku: s}) RETURN max(p.curve_complete) AS m",
            {"skus": [r["sku"] for r in rows]},
        ).fetchall()[0]["m"]
        assert complete <= launch


# ---------------------------------------------------------------- idempotence and retries


def _small(frames: BaseFrames) -> BaseFrames:
    return slice_frames(frames, fixture_skus(frames)[:20])


def _build(conn: relate.Connection, frames: BaseFrames, stats: RetryStats | None = None) -> None:
    build_base(
        conn,
        frames,
        themes=get_themes(),
        embed=hash_embed,
        dims=FIXTURE_DIMS,
        batch_size=500,
        stats=stats,
    )


def test_loading_twice_leaves_counts_unchanged(fixture_frames: BaseFrames) -> None:
    frames = _small(fixture_frames)
    conn = open_store()
    apply_schema(conn, dims=FIXTURE_DIMS)
    _build(conn, frames)
    first = store_counts(conn)
    _build(conn, frames)
    assert store_counts(conn) == first == expected_counts(frames, get_themes())
    conn.close()


def test_retryable_batch_is_retried_and_reported(
    fixture_frames: BaseFrames, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = build_mod.run_query
    failed: set[str] = set()

    def flaky(conn: relate.Connection, name: str, params: dict[str, Any] | None = None) -> Any:
        if name.startswith("load/") and name not in failed:
            failed.add(name)
            err = relate.Error("write-write conflict")
            err.retryable = True  # type: ignore[attr-defined]
            raise err
        return real(conn, name, params)

    monkeypatch.setattr(build_mod, "run_query", flaky)
    frames = _small(fixture_frames)
    conn = open_store()
    apply_schema(conn, dims=FIXTURE_DIMS)
    stats = RetryStats()
    _build(conn, frames, stats)
    # every base load query failed once and was retried (later WPs add their own load queries)
    base = {
        f"load/{n}"
        for n in (
            "bought",
            "customers",
            "has_theme",
            "product_embeddings",
            "products",
            "sold",
            "themes",
            "weeks",
        )
    }
    assert failed == base
    assert stats.retries == len(base)
    assert stats.gave_up == 0
    assert store_counts(conn) == expected_counts(frames, get_themes())
    conn.close()


# ---------------------------------------------------------------- store lifecycle


def test_prepare_refuses_existing_store_without_force(tmp_path: Path) -> None:
    cfg = get_config()
    target = tmp_path / "store"
    target.mkdir()
    (target / "manifest.json").write_text("{}")
    with pytest.raises(StoreExistsError, match="--force"):
        prepare_store_path(target, force=False, cfg=cfg)
    with pytest.raises(StoreExistsError, match="refusing"):
        prepare_store_path(target, force=True, cfg=cfg)  # outside stores/planning and stores/tmp
    assert (target / "manifest.json").exists()
    prepare_store_path(tmp_path / "fresh", force=False, cfg=cfg)  # absent target: fine


def _cfg_rooted_at(root: Path, working: Path | None = None) -> ProjectConfig:
    """Settings whose stores live under `root` (a fake repo root)."""
    cfg = get_config()
    paths = cfg.paths.model_copy(
        update={
            "working_store": working or root / "stores" / "planning",
            "tmp_stores": root / "stores" / "tmp",
            "committed_store": root / "stores" / "forecasttrail.rl",
        }
    )
    return cfg.model_copy(update={"paths": paths})


def test_force_wipes_only_allowed_locations(tmp_path: Path) -> None:
    cfg = _cfg_rooted_at(tmp_path)
    paths = cfg.paths
    root = tmp_path
    assert wipe_allowed(paths.working_store, cfg, root=root)
    assert wipe_allowed(paths.tmp_stores / "track-a", cfg, root=root)
    assert wipe_allowed(paths.tmp_stores / "wp2-test.rl", cfg, root=root)
    assert not wipe_allowed(paths.tmp_stores, cfg, root=root)
    assert not wipe_allowed(tmp_path / "stores", cfg, root=root)
    assert not wipe_allowed(tmp_path / "stores" / "forecasttrail.rl", cfg, root=root)
    assert not wipe_allowed(paths.tmp_stores / ".." / "forecasttrail.rl", cfg, root=root)
    # the same layout outside the repo root is never wiped
    assert not wipe_allowed(paths.working_store, cfg, root=tmp_path / "elsewhere")
    victim = paths.tmp_stores / "track-a"
    victim.mkdir(parents=True)
    (victim / "manifest.json").write_text("{}")
    prepare_store_path(victim, force=True, cfg=cfg, root=root)
    assert not victim.exists()


@pytest.mark.parametrize(
    "working",
    [
        pytest.param(lambda root: root, id="repo-root"),
        pytest.param(lambda root: root / "stores", id="stores-dir"),
        pytest.param(lambda root: root.parent, id="outside-repo"),
        pytest.param(lambda root: root / "stores" / "forecasttrail.rl", id="committed-store"),
        pytest.param(lambda root: root / "data", id="data"),  # FT_STORE=data FORCE=1
        pytest.param(lambda root: root / "data" / "processed", id="data-processed"),
        pytest.param(lambda root: root / "src", id="src"),
        pytest.param(lambda root: root / "docs", id="docs"),
        pytest.param(
            lambda root: root / "stores" / "tmp", id="tmp-stores-dir"
        ),  # FT_STORE=stores/tmp
    ],
)
def test_force_refuses_dangerous_working_store(tmp_path: Path, working: Any) -> None:
    """FT_STORE / --store can point the working store anywhere: --force must still refuse the
    repo root, stores/, anything outside stores/ (data, src, docs, ...), anything outside the
    repo and ancestors of the committed store."""
    root = tmp_path / "repo"
    target = working(root)
    cfg = _cfg_rooted_at(root, working=target)
    target.mkdir(parents=True, exist_ok=True)
    keep = target / "keep.txt"
    keep.write_text("x")
    assert not wipe_allowed(target, cfg, root=root)
    with pytest.raises(StoreExistsError, match="refusing"):
        prepare_store_path(target, force=True, cfg=cfg, root=root)
    assert keep.exists()


def test_force_refuses_symlink_out_of_stores(tmp_path: Path) -> None:
    """A store path inside stores/tmp that is a symlink to a folder outside the repo is refused."""
    root = tmp_path / "repo"
    cfg = _cfg_rooted_at(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    keep = outside / "keep.txt"
    keep.write_text("x")
    link = cfg.paths.tmp_stores / "track-a"
    link.parent.mkdir(parents=True)
    link.symlink_to(outside, target_is_directory=True)
    assert not wipe_allowed(link, cfg, root=root)
    with pytest.raises(StoreExistsError, match="refusing"):
        prepare_store_path(link, force=True, cfg=cfg, root=root)
    assert keep.exists()
