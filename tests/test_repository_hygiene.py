"""Repository hygiene: naming, documentation and workflow files."""

from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
    "site",
}
TEXT_SUFFIXES = {".css", ".html", ".md", ".ps1", ".py", ".sh", ".toml", ".txt", ".yaml", ".yml"}
FORBIDDEN = ("kage" + "xe", "base" + "44")
CANONICAL_REPOSITORY = "kirasync2748/kirasync2748-bot"
STALE_REPOSITORY = "kirasync2748/" + "kirasync2748" + "bot"


def _text_files() -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = sorted(name for name in dirnames if name not in SKIP_DIRS)
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if path.suffix.lower() in TEXT_SUFFIXES:
                files.append(path)
    return files


def test_old_account_and_platform_names_are_gone():
    offenders = []
    for path in _text_files():
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        offenders.extend(f"{path.relative_to(ROOT)}: {word}" for word in FORBIDDEN if word in text)

    assert offenders == []


def test_canonical_repository_name_is_used():
    offenders = [
        str(path.relative_to(ROOT))
        for path in _text_files()
        if STALE_REPOSITORY in path.read_text(encoding="utf-8", errors="ignore").lower()
    ]

    assert offenders == [], f"Use {CANONICAL_REPOSITORY}, not the hyphen-less name: {offenders}"


def test_workflows_are_valid_yaml_with_jobs():
    workflows = sorted((ROOT / ".github" / "workflows").glob("*.yml"))

    assert workflows
    for path in workflows:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        assert isinstance(data, dict), path
        assert "on" in data, path
        assert data["jobs"], path


def test_mkdocs_navigation_points_at_existing_pages():
    config = yaml.load((ROOT / "mkdocs.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)

    assert config["theme"]["name"] == "material"
    for entry in config["nav"]:
        target = next(iter(entry.values()))
        if target.startswith("http"):
            continue
        assert (ROOT / "docs" / target).is_file(), target
