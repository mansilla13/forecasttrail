"""SEAM: FT_STORE / FT_RAW_DIR overrides, build-step and experiment registries, `ft` CLI."""

from __future__ import annotations

import sys
import types
from collections.abc import Iterator
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from forecasttrail import cli, steps
from forecasttrail.cli import app
from forecasttrail.config import ROOT, apply_path_overrides, get_config
from forecasttrail.steps import (
    BUILD_STEPS,
    EXPERIMENTS,
    NotImplementedSlotError,
    Registry,
    Slot,
    UnknownSlotError,
    write_report,
)

runner = CliRunner()


def _flat(text: str) -> str:
    """Collapse whitespace: Rich wraps CLI messages at the terminal width (path-length dependent)."""
    return " ".join(text.split())


@pytest.fixture
def clean_config() -> Iterator[None]:
    get_config.cache_clear()
    yield
    get_config.cache_clear()


# ---------------------------------------------------------------- overrides (ADR-0006)


def test_overrides_absolute_and_relative() -> None:
    paths = get_config().paths
    out = apply_path_overrides(paths, {"FT_STORE": "/abs/store", "FT_RAW_DIR": "stores/tmp/raw"})
    assert out.working_store == Path("/abs/store")
    assert out.raw_dir == ROOT / "stores" / "tmp" / "raw"  # relative -> repo root, not cwd
    assert out.processed_dir == paths.processed_dir


def test_overrides_ignore_unset_and_empty() -> None:
    paths = get_config().paths
    assert apply_path_overrides(paths, {}) == paths
    assert apply_path_overrides(paths, {"FT_STORE": "  "}) == paths


def test_get_config_reads_env(monkeypatch: pytest.MonkeyPatch, clean_config: None) -> None:
    monkeypatch.setenv("FT_STORE", "stores/tmp/track-a/planning")
    monkeypatch.setenv("FT_RAW_DIR", "/main/checkout/data/raw")
    get_config.cache_clear()
    paths = get_config().paths
    assert paths.working_store == ROOT / "stores" / "tmp" / "track-a" / "planning"
    assert paths.raw_dir == Path("/main/checkout/data/raw")


# ---------------------------------------------------------------- registries
# Tests never register on the global BUILD_STEPS / EXPERIMENTS (tracks add real slot modules):
# they use throwaway Registry instances and monkeypatch the ones forecasttrail.cli reads.


def test_global_registries_declare_slots_in_order() -> None:
    """Static declarations only: independent of which slot modules exist."""
    assert BUILD_STEPS.names == ["base", "cycles", "simulation", "analogs"]
    assert EXPERIMENTS.names == ["e1", "e2", "e3a", "fva", "e4", "e3b", "e3c"]
    assert [n for n, slot in EXPERIMENTS.slots.items() if slot.llm] == ["e3b", "e3c"]
    assert callable(BUILD_STEPS.get("base"))  # the base step exists since the seam


def _ok(ctx: steps.BuildContext) -> bool:
    return True


def _fake_build_registry(*, implemented: tuple[str, ...]) -> Registry[steps.BuildStep]:
    reg = Registry[steps.BuildStep](
        "build step",
        [
            Slot("base", "ft_test_fake.base", "WPx"),
            Slot("later", "ft_test_fake.later", "WPy"),
        ],
    )
    for name in implemented:
        reg.register(name)(_ok)
    return reg


def test_registry_errors() -> None:
    reg = Registry[steps.BuildStep](
        "build step",
        [Slot("a", "forecasttrail.no_such_module", "WPx"), Slot("b", "forecasttrail.config", "")],
    )
    with pytest.raises(UnknownSlotError, match="unknown build step 'zz'"):
        reg.get("zz")
    with pytest.raises(NotImplementedSlotError, match="not implemented yet"):
        reg.get("a")
    with pytest.raises(UnknownSlotError, match="not declared"):
        reg.register("zz")
    assert reg.available() == []


def test_registry_register_resolve_and_order() -> None:
    reg = Registry[steps.BuildStep](
        "build step", [Slot("first", "x.first", ""), Slot("second", "x.second", "")]
    )

    @reg.register("second")
    def second(ctx: steps.BuildContext) -> bool:
        return True

    @reg.register("first")
    def first(ctx: steps.BuildContext) -> bool:
        return True

    assert reg.resolve(None) == ["first", "second"]
    assert reg.resolve(["second", "first"]) == ["first", "second"]  # declared order wins
    with pytest.raises(ValueError, match="twice"):
        reg.register("first")(second)


def test_fake_slot_module_does_not_collide_with_real_slots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slot module importable from tmp registers into its own registry, even under a real
    slot name ('cycles'), and leaves the global BUILD_STEPS untouched."""
    holder = types.ModuleType("ft_test_fake_registry")
    holder.REG = Registry[steps.BuildStep](  # type: ignore[attr-defined]
        "build step", [Slot("cycles", "ft_test_fake_cycles", "WPx")]
    )
    monkeypatch.setitem(sys.modules, "ft_test_fake_registry", holder)
    (tmp_path / "ft_test_fake_cycles.py").write_text(
        "from ft_test_fake_registry import REG\n\n\n"
        "@REG.register('cycles')\n"
        "def cycles(ctx):\n"
        "    return True\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "ft_test_fake_cycles", raising=False)
    before = dict(BUILD_STEPS._funcs)
    fake = holder.REG.get("cycles")  # type: ignore[attr-defined]
    assert fake.__module__ == "ft_test_fake_cycles"
    assert holder.REG.available() == ["cycles"]  # type: ignore[attr-defined]
    assert BUILD_STEPS._funcs == before
    sys.modules.pop("ft_test_fake_cycles", None)


def test_write_report_lists_results(tmp_path: Path) -> None:
    results = tmp_path / "results"
    results.mkdir()
    pd.DataFrame({"x": [1, 2]}).to_csv(results / "e1.csv", index=False)
    text = write_report(results, tmp_path / "report.md").read_text()
    assert "| e1 | `results/e1.csv` | 2 |" in text


# ---------------------------------------------------------------- CLI (fake registries)


def test_cli_build_unknown_step(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "BUILD_STEPS", _fake_build_registry(implemented=("base",)))
    result = runner.invoke(app, ["build", "--step", "nope"])
    assert result.exit_code != 0
    assert "unknown build step" in _flat(result.output)


def test_cli_build_not_implemented_step(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "BUILD_STEPS", _fake_build_registry(implemented=("base",)))
    result = runner.invoke(app, ["build", "--step", "later"])
    assert result.exit_code != 0
    assert "not implemented yet" in _flat(result.output)


def test_cli_build_later_step_needs_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "BUILD_STEPS", _fake_build_registry(implemented=("base", "later")))
    result = runner.invoke(app, ["build", "--step", "later", "--store", str(tmp_path / "s")])
    assert result.exit_code == 1
    assert "run `ft build --step base` first" in _flat(result.output)
    result = runner.invoke(app, ["build", "--step", "later", "--force"])
    assert result.exit_code == 1
    assert "only valid when the base step runs" in _flat(result.output)


def test_cli_build_runs_steps_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    reg = _fake_build_registry(implemented=())
    for name in ("later", "base"):
        reg.register(name)(lambda ctx, name=name: calls.append(name) is None)
    monkeypatch.setattr(cli, "BUILD_STEPS", reg)
    result = runner.invoke(app, ["build", "--store", str(tmp_path / "s")])
    assert result.exit_code == 0, result.output
    assert calls == ["base", "later"]


def test_cli_eval_runs_registered_experiment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = get_config()
    results = tmp_path / "eval" / "results"
    patched = cfg.model_copy(update={"paths": cfg.paths.model_copy(update={"eval_dir": results})})
    monkeypatch.setattr(cli, "get_config", lambda: patched)
    reg = Registry[steps.Experiment]("experiment", [Slot("ex", "ft_test_fake.ex", "WPx")])

    @reg.register("ex")
    def ex(ctx: steps.EvalContext) -> pd.DataFrame:
        return pd.DataFrame({"mae": [1.0]})

    monkeypatch.setattr(cli, "EXPERIMENTS", reg)
    result = runner.invoke(app, ["eval"])
    assert result.exit_code == 0, result.output
    assert pd.read_csv(results / "ex.csv")["mae"].tolist() == [1.0]
    assert "| ex |" in (tmp_path / "eval" / "report.md").read_text()
    assert runner.invoke(app, ["eval", "e9"]).exit_code != 0
