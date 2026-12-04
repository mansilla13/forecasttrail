"""Raw file access: download (only when missing), SHA-256 verification, xlsx reading."""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

import pandas as pd

from forecasttrail.config import get_config
from forecasttrail.ingest.clean import RAW_COLUMNS

Fetcher = Callable[[str, Path], None]
_CHUNK = 1 << 20


class ChecksumError(RuntimeError):
    """The raw file does not match the pinned SHA-256."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def http_fetch(url: str, dest: Path) -> None:
    """Download `url` to `dest` (stdlib only)."""
    with urllib.request.urlopen(url, timeout=120) as resp, dest.open("wb") as fh:
        shutil.copyfileobj(resp, fh)


def download_raw(
    dest_dir: Path,
    *,
    filename: str | None = None,
    url: str | None = None,
    expected_sha256: str | None = None,
    fetch: Fetcher | None = None,
) -> Path:
    """Fetch the raw xlsx (UCI zip, settings.data.download_url), verify SHA-256, return its path.

    Never re-downloads: if the file is already in `dest_dir` it is only verified. Otherwise
    `url` is fetched (a .zip is unpacked for `filename`, anything else is saved as is).
    Verification is skipped only when no SHA-256 is pinned (empty string).
    Defaults come from settings.data.
    """
    if filename is None or url is None or expected_sha256 is None:
        data = get_config().data
        filename = filename or data.raw_file
        url = url or data.download_url
        expected_sha256 = data.raw_sha256 if expected_sha256 is None else expected_sha256
    target = dest_dir / filename
    if not target.exists():
        dest_dir.mkdir(parents=True, exist_ok=True)
        _download(url, target, fetch or http_fetch)
    if expected_sha256:
        actual = sha256_file(target)
        if actual != expected_sha256:
            raise ChecksumError(
                f"{target} has SHA-256 {actual}, expected {expected_sha256} (settings.data)"
            )
    return target


def _download(url: str, target: Path, fetch: Fetcher) -> None:
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        tmp_file = Path(tmp) / "download"
        fetch(url, tmp_file)
        if zipfile.is_zipfile(tmp_file):
            with zipfile.ZipFile(tmp_file) as zf:
                member = next((n for n in zf.namelist() if Path(n).name == target.name), None)
                if member is None:
                    raise FileNotFoundError(f"{target.name} not found in {url}")
                with zf.open(member) as src, (Path(tmp) / target.name).open("wb") as dst:
                    shutil.copyfileobj(src, dst)
            (Path(tmp) / target.name).replace(target)
        else:
            tmp_file.replace(target)


def read_raw(path: Path) -> pd.DataFrame:
    """Read every sheet of the raw xlsx (2009-2010 and 2010-2011) into one frame.

    Row counts per sheet are kept in `attrs["sheet_rows"]`.
    """
    text = {c: str for c in ("Invoice", "StockCode", "Description", "Country")}
    sheets = pd.read_excel(path, sheet_name=None, dtype=text)  # type: ignore[arg-type]
    frames = [df.loc[:, list(RAW_COLUMNS)] for df in sheets.values()]
    out = pd.concat(frames, ignore_index=True)
    out.attrs["sheet_rows"] = {str(name): len(df) for name, df in sheets.items()}
    return out
