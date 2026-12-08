"""Typed settings: config/settings.toml for project values, .env for secrets."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
SETTINGS_FILE = ROOT / "config" / "settings.toml"


class Paths(BaseModel):
    raw_dir: Path
    processed_dir: Path
    ground_truth_dir: Path
    data_readme: Path
    working_store: Path
    committed_store: Path
    queries_dir: Path
    themes_file: Path
    tmp_stores: Path
    fastembed_cache: Path
    eval_dir: Path
    viewer_data: Path

    def resolved(self) -> Paths:
        """Return a copy with every path made absolute against the repo root."""
        return Paths(**{k: ROOT / v for k, v in self.model_dump().items()})


class DataCfg(BaseModel):
    uci_id: int
    raw_file: str
    download_url: str
    raw_sha256: str
    stockcode_pattern: str
    week_anchor: str
    price_bands: int
    price_band_weeks: int = Field(ge=1)
    attribution: str


class ScopeCfg(BaseModel):
    forecast_top_n: int
    forecast_min_weeks: int
    launch_min_weeks_after_start: int
    launch_min_weeks_after_launch: int
    validation_launch_from: str
    validation_launch_to: str
    test_launch_from: str
    test_launch_to: str


class CyclesCfg(BaseModel):
    first: str
    count: int
    horizons: list[int]


class ModelCfg(BaseModel):
    objective: str
    lags: list[int]
    rolling_windows: list[int]
    shap_top_k: int
    seed: int
    version: str
    version_format: str
    season_length: int = Field(ge=2)
    christmas_weeks: tuple[int, int]
    christmas_derivation_window: int = Field(ge=1)
    christmas_derivation_baseline_weeks: int = Field(ge=1, le=52)
    theme_momentum_weeks: int = Field(ge=1)
    n_estimators: int = Field(ge=1)
    learning_rate: float = Field(gt=0)
    num_leaves: int = Field(ge=2)
    min_child_samples: int = Field(ge=1)
    tweedie_variance_power: float = Field(gt=1, lt=2)
    num_threads: int = Field(ge=1)
    quantiles: tuple[float, float]
    conformal_weeks: int = Field(ge=2)


class EmbeddingsCfg(BaseModel):
    model: str
    dimensions: int


class BuildCfg(BaseModel):
    """Base-graph load (WP2): UNWIND batch size and embedding batch size."""

    batch_size: int = Field(ge=1)
    embed_batch_size: int = Field(ge=1)


# The vector SEARCH in queries/analog/day0.cypher keeps a literal `LIMIT 50`: a `$pool` parameter
# works in Relate, but every caller of the frozen analog/day0 contract (agent tools, tests) would
# then have to pass it. The day-0 candidate pool and every k therefore must not exceed it
# (tests/test_analog.py checks the query text against this constant).
DAY0_SEARCH_LIMIT = 50


class AnalogCfg(BaseModel):
    k: int
    w_theme: float
    w_price: float
    curve_weeks: int = Field(ge=2)
    day0_pool: int = Field(ge=1)
    week1_pool: int = Field(ge=1)
    grid_w_theme: list[float]
    grid_w_price: list[float]
    grid_k: list[int]
    grid_mix: list[float]
    grid_shrink: list[float]
    bootstrap_resamples: int = Field(ge=1)
    bootstrap_seed: int
    ci_level: float = Field(gt=0, lt=1)
    graph_split: str
    graph_based_on_top: int = Field(ge=1)
    # E4 sensitivity "themes forced on" (pre-committed in ADR-0005): day-0 analogs with w_theme =
    # the smallest nonzero value of grid_w_theme, every other tuned value fixed, no retuning.
    sensitivity_themes_forced: bool = False

    @model_validator(mode="after")
    def _sensitivity_needs_nonzero_theme_weight(self) -> AnalogCfg:
        if self.sensitivity_themes_forced and not any(w > 0 for w in self.grid_w_theme):
            raise ValueError(
                "analog.sensitivity_themes_forced needs a nonzero value in grid_w_theme"
            )
        return self

    @model_validator(mode="after")
    def _pool_within_search_limit(self) -> AnalogCfg:
        too_big = {"day0_pool": self.day0_pool, "k": self.k, "max(grid_k)": max(self.grid_k)}
        bad = {name: v for name, v in too_big.items() if v > DAY0_SEARCH_LIMIT}
        if bad or self.day0_pool < max(self.k, *self.grid_k):
            raise ValueError(
                f"analog: need k, grid_k <= day0_pool <= {DAY0_SEARCH_LIMIT} (the SEARCH LIMIT in "
                f"queries/analog/day0.cypher); got day0_pool={self.day0_pool}, k={self.k}, "
                f"grid_k={self.grid_k}"
            )
        return self


class SimulationCfg(BaseModel):
    seed: int
    data_revisions_per_cycle: int = Field(ge=0)
    price_changes_per_cycle: int = Field(ge=0)
    model_bump_cycle: int  # 1-based; outside 1..cycles.count means no bump
    revision_range: tuple[float, float]
    revision_weeks: tuple[int, int]
    price_deltas: list[float]
    model_bump_version: str
    model_bump_params: dict[str, float | int]
    overrides_per_planner: int = Field(ge=0)
    christmas_theme: str
    christmas_line_ratio: float = Field(gt=0)
    christmas_uplift: float
    stockout_window: int = Field(ge=1)
    stockout_drop_ratio: float = Field(ge=0)
    stockout_min_units: float = Field(ge=0)
    stockout_correction: float = Field(gt=0)
    stockout_max_delta: float = Field(gt=0)
    random_delta: float = Field(gt=0)
    stockout_min_delta: float = Field(ge=0)
    informed_threshold: float = Field(ge=0)
    informed_fraction: float = Field(gt=0, le=1)
    informed_noise: float = Field(ge=0)


class EvalCfg(BaseModel):
    """WP5 experiments (E1, E2, E3a, FVA): bootstrap and scoring parameters."""

    bootstrap_resamples: int = Field(ge=100)
    bootstrap_seed: int
    ci_level: float = Field(gt=0, lt=1)
    mase_season: int = Field(ge=1)
    ets_season_length: int = Field(ge=1)
    e2_ablate: str
    e3a_min_organic_change: float = Field(ge=0)
    e3a_organic_sample: int = Field(ge=1)
    e3a_sample_seed: int
    e3a_effect_threshold: float = Field(gt=0)
    e3a_refit_tolerance: float = Field(gt=0)
    e3a_decoys_per_kind: int = Field(ge=1)
    e3a_decoy_revision_offset: int = Field(ge=1)
    e3a_readweek_decoys: int = Field(ge=1)
    e3a_readweek_decoy_seed: int
    e3a_lineage_s1_max_drop: float = Field(ge=0, lt=1)


class ExplainCfg(BaseModel):
    """Week-level change lineage (ADR-0022): explain/change_lineage $eps."""

    lineage_epsilon: float = Field(gt=0)


class AgentCfg(BaseModel):
    row_cap: int = Field(ge=1)
    scope_page_size: int = Field(ge=1)
    explain_default_version: Literal["v1", "v2"]
    explain_queries: dict[str, str]
    statement_timeout_s: float = Field(gt=0)
    override_delta_min: float = Field(ge=-1)
    override_delta_max: float = Field(gt=0)
    bolt_user: str
    analog_text_launch: date


LlmProvider = Literal["ollama", "anthropic", "openai"]


class LlmCfg(BaseModel):
    """Planner / override agent model (optional; demo and writers need none). ADR-0013."""

    provider: LlmProvider
    base_url: str
    models: dict[str, str]
    ollama_fallback_model: str
    thinking: bool
    request_timeout_s: float = Field(gt=0)
    smoke_question: str
    smoke_connect_timeout_s: float = Field(gt=0)
    smoke_missing_phrases: list[str] = Field(default_factory=list)


class DemoCfg(BaseModel):
    """`make demo` picks (no LLM): explained forecast change and cold-start example."""

    sku: str
    week: str
    cycle_from: str
    cycle_to: str
    cold_start_sku: str


class WritersCfg(BaseModel):
    """`make writers`: two writers through `relate serve` on a scratch copy of the store."""

    scratch_store: Path
    ready_timeout_s: float = Field(gt=0)
    writer_timeout_s: float = Field(gt=0)
    skus_per_tx: int = Field(ge=1)
    override_pause_s: float = Field(ge=0)


class GraphCfg(BaseModel):
    """Write-conflict retry policy used by graph.with_retry (embedded and Bolt writers)."""

    retry_attempts: int = Field(ge=1)
    retry_backoff_s: float = Field(ge=0)
    retry_max_wait_s: float = Field(ge=0)


class ExportCfg(BaseModel):
    """WP8 single-file export: size limit and the owner's PCA trigger (docs/plan.md WP8)."""

    max_mb: float = Field(gt=0)
    pca_trigger_mb: float = Field(gt=0)
    drop_properties: list[str] = Field(default_factory=list)  # 'Owner.key', export only


class ViewerShotsCfg(BaseModel):
    """WP8 part 2: viewer screenshots + GIF of one explanation path (`make viewer-gif`)."""

    sku: str
    week: str
    cycle_from: str
    cycle_to: str
    override_cycle: str  # cycle of the (simulated) override shown in shot (b)
    width: int = Field(ge=320)
    height: int = Field(ge=240)  # minimum; grown so the side panel fits
    frame_delay_ms: int = Field(ge=100)
    redraw_wait_ms: int = Field(ge=0)  # Cytoscape redraws on the next animation frame
    gif_colors: int = Field(ge=2, le=256)  # GIF palette size
    out_dir: Path  # relative to the repo root
    name: str  # file stem: <name>.gif, <name>_a.png, <name>_b.png
    caption_height: int = Field(ge=10)  # px of the caption bar on top of each frame
    readme_width: int = Field(ge=200)  # px the README shows the GIF at
    min_readable_px: float = Field(gt=0)  # narrated numbers' font px after scaling to it
    fva_verbs: dict[str, str]  # 'negative' / 'positive' -> verb of the shot (b) caption
    captions: dict[str, str]  # frame label -> caption template (fields from the viewer JSON)


class ViewerCfg(BaseModel):
    """WP8 viewer JSON export (`ft export-json`)."""

    candidate_limit: int = Field(ge=1)  # safety cap on the candidate queries (hitting it fails)
    cold_start_target: int = Field(ge=1)  # about this many launches: every k-th, k = ceil(n/target)
    float_digits: int = Field(ge=1)
    max_json_mb: float = Field(gt=0)
    shots: ViewerShotsCfg


class ProjectConfig(BaseModel):
    paths: Paths
    data: DataCfg
    scope: ScopeCfg
    cycles: CyclesCfg
    model: ModelCfg
    embeddings: EmbeddingsCfg
    build: BuildCfg
    analog: AnalogCfg
    simulation: SimulationCfg
    eval: EvalCfg
    explain: ExplainCfg
    agent: AgentCfg
    llm: LlmCfg
    demo: DemoCfg
    writers: WritersCfg
    graph: GraphCfg
    export: ExportCfg
    viewer: ViewerCfg


class Secrets(BaseSettings):
    """Values from the environment or .env. Never logged."""

    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    ft_llm_provider: str | None = None  # overrides settings [llm] provider
    ft_llm_model: str | None = None  # overrides settings [llm] models.<provider>
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    ft_bolt_uri: str = "bolt://localhost:7687"
    ft_bolt_token: str | None = None

    def api_key(self, provider: str) -> str | None:
        """The key a provider needs (None for ollama: local, no key)."""
        return {"anthropic": self.anthropic_api_key, "openai": self.openai_api_key}.get(provider)


def _read_toml(path: Path) -> dict[str, Any]:
    with path.open("rb") as fh:
        return tomllib.load(fh)


# Environment overrides for parallel worktrees (ADR-0006): env var -> Paths field.
PATH_OVERRIDES: dict[str, str] = {"FT_STORE": "working_store", "FT_RAW_DIR": "raw_dir"}


def apply_path_overrides(paths: Paths, env: Mapping[str, str]) -> Paths:
    """Replace paths named in PATH_OVERRIDES by non-empty env values.

    Absolute values are kept; relative ones are resolved against the repo root (not the cwd).
    `ft build --store` still wins over FT_STORE (the CLI option is applied after this).
    """
    update = {
        field: ROOT / Path(env[var]).expanduser()
        for var, field in PATH_OVERRIDES.items()
        if env.get(var, "").strip()
    }
    return paths.model_copy(update=update) if update else paths


@lru_cache(maxsize=1)
def get_config(path: Path = SETTINGS_FILE) -> ProjectConfig:
    """Settings from settings.toml, paths absolute, with FT_STORE / FT_RAW_DIR applied.

    Cached: tests that change the environment call `get_config.cache_clear()`.
    """
    cfg = ProjectConfig.model_validate(_read_toml(path))
    paths = apply_path_overrides(cfg.paths.resolved(), os.environ)
    return cfg.model_copy(update={"paths": paths})


@lru_cache(maxsize=1)
def get_themes(path: Path | None = None) -> dict[str, list[str]]:
    """Curated themes: theme name -> whole-word keywords (upper case), from paths.themes_file."""
    raw = _read_toml(path or get_config().paths.themes_file)["themes"]
    return {str(name).upper(): [str(w).upper() for w in words] for name, words in raw.items()}


@lru_cache(maxsize=1)
def get_secrets() -> Secrets:
    return Secrets()
