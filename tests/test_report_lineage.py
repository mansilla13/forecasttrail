"""eval/report.md lines of the E3a two-arm section derived from the CSVs (WP5.3 report round)."""

from __future__ import annotations

import pandas as pd

from forecasttrail.config import get_config
from forecasttrail.experiments.report import _bump_s2, _last_week_readers, _lost_carriers


def test_s1_limit_is_the_pre_registered_value() -> None:
    assert get_config().eval.e3a_lineage_s1_max_drop == 0.10  # ADR-0022 section 4


def test_last_week_readers_come_from_driver_reads() -> None:
    m = get_config().model
    want = [f"lag_{k}" for k in m.lags if k == 1] + [f"rolling_{w}" for w in m.rolling_windows]
    got = _last_week_readers()
    assert all(n in got for n in want) and "price" not in got and "lag_52" not in got


def test_lost_carriers_counts_by_old_driver() -> None:
    lost = pd.DataFrame(
        [
            {"value": 3.0, "reason": "no_reader", "pairs": "c:a 2011-W32 (sku_age); "
             "c:b 2011-W33 (lag_52); c:c 2011-W34 (sku_age)"},
            {"value": 0.0, "reason": "eps", "pairs": float("nan")},
        ]
    )  # fmt: skip
    lines = _lost_carriers(lost)
    assert "all 3 via drivers that do not read the changed weeks (sku_age 2, lag_52 1)" in lines[0]
    assert lines[-1].startswith("*Interpretation (not a measured result):*")
    assert "(here sku_age, lag_52)" in lines[-1]
    assert _lost_carriers(lost.assign(value=0.0, pairs=float("nan"))) == []


def _case(**kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "group": "model_bump", "sku": "S1", "week": "2011-W37", "c1": "2011-W34",
        "c2": "2011-W35", "change_id": "chg:2011-W35:model_bump", "kind": "model_bump",
        "description": "bump", "first_cause_old": "bump", "first_cause_new": "bump",
        "first_driver_old": "base_value", "first_driver_new": "base_value",
        "top1_old": True, "top1_new": True, "top3_old": True, "top3_new": True,
        "n_causes_old": 1, "n_causes_new": 1, "model_cause_old": True, "model_cause_new": True,
    }  # fmt: skip
    return {**base, **kw}


def test_bump_s2_explains_the_differing_pair() -> None:
    cases = pd.DataFrame(
        [
            _case(),
            _case(sku="S2", first_cause_old="rev", first_driver_old="sku_age", top1_old=False,
                  n_causes_old=2),
            _case(group="data_revision", sku="S2", change_id="chg:2011-W35:data_revision:S2",
                  kind="data_revision", description="rev"),
        ]
    )  # fmt: skip
    notes = pd.DataFrame(
        [{"section": "note", "name": f"model_bump pairs whose base_value row carries the bump "
          f"({a})", "value": 2.0} for a in ("old", "new")]
    )  # fmt: skip
    (line,) = [x for x in _bump_s2(notes, cases) if x]
    assert line.startswith("S2 model_bump: 1 of 2 model_bump pairs differs (SKU S2, 2011-W34 → W35")
    assert "the SKU's own 2011-W35 data_revision first (via sku_age)" in line
    assert "so the bump becomes top-1" in line
    assert line.endswith("the base_value row carries the bump in 2/2 pairs in both arms.")
