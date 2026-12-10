"""docs/devpost.md is pasted into Devpost, where relative links and image paths do not resolve."""

import re
from pathlib import Path

DEVPOST = Path(__file__).resolve().parents[1] / "docs" / "devpost.md"
ABSOLUTE = ("https://", "http://")


def _targets(text: str) -> list[str]:
    md_links = re.findall(r"\]\(\s*<?([^)\s>]+)", text)  # [text](target) and ![alt](target)
    html_src = re.findall(r"""(?:src|href|srcset)\s*=\s*["']([^"']+)["']""", text)
    ref_defs = re.findall(r"^\s*\[[^\]]+\]:\s*(\S+)", text, flags=re.MULTILINE)
    return md_links + html_src + ref_defs


def test_devpost_has_no_relative_links_or_images() -> None:
    text = DEVPOST.read_text(encoding="utf-8")
    relative = [t for t in _targets(text) if not t.startswith(ABSOLUTE)]
    assert relative == [], f"relative links/images in devpost.md: {relative}"


def test_devpost_repo_links_use_the_public_urls() -> None:
    text = DEVPOST.read_text(encoding="utf-8")
    repo = [t for t in _targets(text) + re.findall(r"https://\S+", text) if "mansilla13" in t]
    for t in repo:
        assert t.startswith(
            (
                "https://github.com/mansilla13/forecasttrail",
                "https://raw.githubusercontent.com/mansilla13/forecasttrail/main/",
                "https://mansilla13.github.io/forecasttrail/",
            )
        ), t


DEMO_VIDEO = "https://youtu.be/DMrKH8nCiLk"


def test_demo_video_link_in_devpost_and_readme_top() -> None:
    assert f"Watch the 2-minute demo: {DEMO_VIDEO}" in DEVPOST.read_text(encoding="utf-8")
    readme = (DEVPOST.parents[1] / "README.md").read_text(encoding="utf-8")
    assert f"[Watch the 2-minute demo]({DEMO_VIDEO})" in readme
    assert readme.index(DEMO_VIDEO) < readme.index("## Why Relate")


VIDEO_SCRIPT = DEVPOST.parent / "video-script.md"
_FILE_EXT = re.compile(r"\.(png|svg|gif|jpe?g|md|rl|py|cypher|json|csv|toml|pdf|parquet)$")


def _looks_like_path(token: str) -> bool:
    if token.startswith(ABSOLUTE) or any(ch.isspace() for ch in token):
        return False  # URLs and shell commands (`make demo`, `git clone …`)
    return "/" in token or bool(_FILE_EXT.search(token))


def _missing_repo_paths(text: str, doc_dir: Path, root: Path) -> list[str]:
    """Backticked paths resolve from the repo root, markdown link targets from the doc's folder."""
    candidates = [(t, root) for t in re.findall(r"`([^`\n]+)`", text)]
    candidates += [(t, doc_dir) for t in re.findall(r"\]\(\s*<?([^)\s>]+)", text)]
    missing = []
    for raw, base in candidates:
        token = raw.split("#", 1)[0]
        if not token or not _looks_like_path(token):
            continue
        hits = list(base.glob(token)) if "*" in token else [base / token]
        if not any(h.exists() for h in hits):
            missing.append(token)
    return missing


def test_video_script_paths_exist() -> None:
    root = DEVPOST.parents[1]
    text = VIDEO_SCRIPT.read_text(encoding="utf-8")
    assert _missing_repo_paths(text, VIDEO_SCRIPT.parent, root) == []
    assert "owner to add" not in text.lower()


def test_video_script_path_check_catches_a_missing_file() -> None:
    root = DEVPOST.parents[1]
    text = "Title: `docs/img/title-card.png`, ![x](img/nope.png), `make demo`, `eval/report.md`."
    missing = _missing_repo_paths(text, VIDEO_SCRIPT.parent, root)
    assert missing == ["docs/img/title-card.png", "img/nope.png"]
