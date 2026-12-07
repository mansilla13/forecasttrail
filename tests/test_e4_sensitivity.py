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
    bootstrap_table,
    evaluate,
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
