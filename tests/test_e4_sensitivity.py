"""E4 "themes forced on" sensitivity row (pre-committed in ADR-0005): config wiring, and the row
leaves the tuned parameters and the main E4 table unchanged."""

from __future__ import annotations

import dataclasses

import numpy as np
import pandas as pd
import pytest
import relate
from pydantic import ValidationError

from forecasttrail.analog.method import (
    THEMES_FORCED,
    AnalogParams,
    GraphReader,
    Launch,
    Tuned,
    bootstrap_draws,
    bootstrap_table,
    evaluate,
    fetch_pool,
    forced_theme_weight,
    sensitivity_table,
    themes_forced_params,
)
from forecasttrail.config import AnalogCfg, get_config

ACFG = get_config().analog
SMALL = ACFG.model_copy(update={"bootstrap_resamples": 200})
TUNED = AnalogParams(w_theme=0.0, w_price=0.05, k=3, mix=0.0, k_week1=3, k_vector=3, shrink=0.25)


def _tuned(weeks: int) -> Tuned:
    return Tuned(TUNED, 1, {"day0": np.ones((2, weeks)), "week1": np.ones((2, weeks))},
                 pd.DataFrame())  # fmt: skip


def test_sensitivity_config_wiring() -> None:
    """The flag is on in settings, the forced weight is the smallest nonzero grid value (no
    separate number in config), and a grid without a nonzero weight is refused."""
    assert ACFG.sensitivity_themes_forced is True
    assert "sensitivity_w_theme" not in AnalogCfg.model_fields  # weight comes from the grid
    expected = min(w for w in ACFG.grid_w_theme if w > 0)
    assert forced_theme_weight(ACFG) == expected
    shuffled = ACFG.model_copy(update={"grid_w_theme": [0.3, 0.0, 0.07, 0.2]})
    assert forced_theme_weight(shuffled) == 0.07
    data = ACFG.model_dump() | {"grid_w_theme": [0.0], "sensitivity_themes_forced": True}
    with pytest.raises(ValidationError, match="sensitivity_themes_forced"):
        AnalogCfg.model_validate(data)
    off = AnalogCfg.model_validate(data | {"sensitivity_themes_forced": False})
    with pytest.raises(ValueError, match="no nonzero"):
        forced_theme_weight(off)


def test_themes_forced_params_change_only_w_theme() -> None:
    before = dataclasses.asdict(TUNED)
    forced = themes_forced_params(TUNED, ACFG)
    assert dataclasses.asdict(TUNED) == before  # tuned params untouched
    assert forced.w_theme == forced_theme_weight(ACFG) and forced.w_theme > 0
    assert dataclasses.replace(forced, w_theme=TUNED.w_theme) == TUNED  # nothing else moved


def test_sensitivity_row_does_not_alter_tuned_params_or_main_table(
    analog_slice: tuple[relate.Connection, list[Launch]],
) -> None:
    conn, launches = analog_slice
    test = [lc for lc in launches if lc.split == "test"]
    tuned = _tuned(SMALL.curve_weeks)
    before = dataclasses.asdict(tuned.params)
    plain = evaluate(GraphReader(conn), test, tuned, SMALL)
    sens = themes_forced_params(tuned.params, SMALL)
    long = evaluate(GraphReader(conn), test, tuned, SMALL, sensitivity=sens)
    assert dataclasses.asdict(tuned.params) == before
    # the added rows are day-0 only, and every other row is identical
    added = long[long["method"] == THEMES_FORCED]
    assert set(added["mode"]) == {"day0"} and len(added) == len(test) * SMALL.curve_weeks
    rest = long[long["method"] != THEMES_FORCED].reset_index(drop=True)
    pd.testing.assert_frame_equal(rest, plain)
    pd.testing.assert_frame_equal(bootstrap_table(long, SMALL), bootstrap_table(plain, SMALL))
    # sensitivity row: CIs bracket the point, paired differences match the point estimates
    row = sensitivity_table(long, SMALL, sens.w_theme).iloc[0]
    main = bootstrap_table(plain, SMALL).set_index(["mode", "method"])
    for metric in ("wape", "total_err"):
        assert row[f"{metric}_lo"] <= row[metric] + 1e-12 <= row[f"{metric}_hi"] + 2e-12
        for ref in ("analog", "vector_knn"):
            expected = row[metric] - main.loc[("day0", ref), metric]
            assert row[f"{metric}_minus_{ref}"] == pytest.approx(expected)
    assert row["w_theme_forced"] == forced_theme_weight(SMALL)


@pytest.fixture(scope="module")
def forced_long(
    analog_slice: tuple[relate.Connection, list[Launch]],
) -> tuple[pd.DataFrame, AnalogParams, list[Launch], relate.Connection]:
    """Long frame with the sensitivity rows on the fixture's test launches."""
    conn, launches = analog_slice
    test = [lc for lc in launches if lc.split == "test"]
    tuned = _tuned(SMALL.curve_weeks)
    sens = themes_forced_params(tuned.params, SMALL)
    long = evaluate(GraphReader(conn), test, tuned, SMALL, sensitivity=sens)
    return long, sens, test, conn


def _day0_curve(long: pd.DataFrame, sku: str, method: str) -> np.ndarray:
    sel = (long["sku"] == sku) & (long["mode"] == "day0") & (long["method"] == method)
    sub = long.loc[sel, ["horizon", "forecast"]]
    return sub.sort_values(by="horizon")["forecast"].to_numpy()


def test_themes_forced_rows_use_forced_params(
    forced_long: tuple[pd.DataFrame, AnalogParams, list[Launch], relate.Connection],
) -> None:
    """On a launch whose day-0 pool shares themes, the forced curve differs from the analog
    curve (the forced w_theme is really used); without shared themes the two are identical."""
    long, sens, test, conn = forced_long
    assert sens.w_theme > TUNED.w_theme
    reader = GraphReader(conn)
    themed: list[str] = []
    for lc in test:
        pool = fetch_pool(reader, lc, SMALL)
        forced = _day0_curve(long, lc.sku, THEMES_FORCED)
        analog = _day0_curve(long, lc.sku, "analog")
        if (pool.shared_themes[pool.in_day0] > 0).any():
            themed.append(lc.sku)
            if not np.allclose(forced, analog):
                break
        else:
            np.testing.assert_allclose(forced, analog)
    else:
        pytest.fail(f"no fixture launch where forced != analog (themed launches: {themed})")
    assert themed, "fixture has no test launch whose day-0 pool shares a theme"


def test_sensitivity_cis_use_main_table_draws(
    forced_long: tuple[pd.DataFrame, AnalogParams, list[Launch], relate.Connection],
) -> None:
    """Recompute the day-0 analog WAPE CI and the forced - analog paired CI from
    `bootstrap_draws`: they match the main table and the sensitivity row, and other draws don't."""
    long, sens, _, _ = forced_long
    main = bootstrap_table(long, SMALL).set_index(["mode", "method"]).loc[("day0", "analog")]
    row = sensitivity_table(long, SMALL, sens.w_theme).iloc[0]
    skus = sorted(long["sku"].unique())
    alpha = (1.0 - SMALL.ci_level) / 2.0

    def parts(method: str) -> tuple[np.ndarray, np.ndarray]:
        sub = long[(long["mode"] == "day0") & (long["method"] == method)]
        f = sub.pivot(index="sku", columns="horizon", values="forecast").loc[skus].to_numpy()
        a = sub.pivot(index="sku", columns="horizon", values="actual").loc[skus].to_numpy()
        return np.abs(f - a).sum(axis=1), np.abs(a).sum(axis=1)

    def boot(method: str, draws: np.ndarray) -> np.ndarray:
        err, act = parts(method)
        return err[draws].sum(axis=1) / act[draws].sum(axis=1)

    def ci(x: np.ndarray) -> tuple[float, float]:
        return float(np.quantile(x, alpha)), float(np.quantile(x, 1 - alpha))

    draws = bootstrap_draws(len(skus), SMALL)
    assert ci(boot("analog", draws)) == pytest.approx((main["wape_lo"], main["wape_hi"]))
    assert ci(boot(THEMES_FORCED, draws)) == pytest.approx((row["wape_lo"], row["wape_hi"]))
    diff = ci(boot(THEMES_FORCED, draws) - boot("analog", draws))
    assert diff == pytest.approx((row["wape_minus_analog_lo"], row["wape_minus_analog_hi"]))
    # control: other draws give another analog CI, so the equality above is informative
    other = bootstrap_draws(len(skus), SMALL.model_copy(update={"bootstrap_seed": 1}))
    assert ci(boot("analog", other)) != pytest.approx((main["wape_lo"], main["wape_hi"]))
