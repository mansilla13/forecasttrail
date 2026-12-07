"""pytest plugin (loaded by tests/conftest.py): Track D (WP8) fixtures.

- `exported_rl`: the single-file store the `store`-marked tests check: `FT_EXPORT_RL` if set (a
  measurement export under stores/tmp), else settings.paths.committed_store; skipped if missing.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from forecasttrail.config import ROOT, get_config


@pytest.fixture(scope="session")
def exported_rl() -> Path:
    env = os.environ.get("FT_EXPORT_RL")
    path = (ROOT / env) if env else get_config().paths.committed_store
    if not path.is_file():
        pytest.skip(f"no exported store at {path} (run `make export`)")
    return path.resolve()
