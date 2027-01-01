"""Security guarantees that must not regress."""

from __future__ import annotations

from pathlib import Path

import pytest

from kirasync_bot.config import REQUIRED_REPOSITORY_PERMISSIONS
from kirasync_bot.errors import KirasyncError, UnverifiedCommitError

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "kirasync_bot"
SOURCE_FILES = sorted(SOURCE.glob("*.py"))


def test_package_has_source_files():
    assert len(SOURCE_FILES) >= 8


@pytest.mark.parametrize("path", SOURCE_FILES, ids=lambda path: path.name)
def test_no_shelling_out_to_git(path: Path):
    """Commits go through the REST API only; nothing spawns a git process."""
    text = path.read_text(encoding="utf-8")

    for marker in ("subprocess", "os.system", "os.exec", "os.spawn", "Popen", "shutil.which"):
        assert marker not in text


@pytest.mark.parametrize("path", SOURCE_FILES, ids=lambda path: path.name)
def test_no_personal_access_tokens(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "ghp_" not in text
    assert "GITHUB_TOKEN" not in text
    assert "personal_access_token" not in text


def test_ref_updates_are_never_forced():
    text = (SOURCE / "commits.py").read_text(encoding="utf-8")

    assert '"force": False' in text
    assert "force=True" not in text


def test_required_permissions_are_least_privilege():
    assert dict(REQUIRED_REPOSITORY_PERMISSIONS) == {
        "contents": "write",
        "metadata": "read",
    }


def test_readme_documents_the_required_permissions():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert "Contents: Read and write" in readme
    assert "Metadata: Read-only" in readme


def test_unverified_commit_error_refuses_to_continue():
    error = UnverifiedCommitError(sha="abc123", reason="unsigned", landed=False)

    assert "Refusing to continue" in str(error)
    assert error.landed is False


def test_all_package_errors_share_one_base_class():
    import kirasync_bot.errors as errors

    for name in errors.__all__ if hasattr(errors, "__all__") else dir(errors):
        candidate = getattr(errors, name)
        if isinstance(candidate, type) and issubclass(candidate, Exception):
            assert issubclass(candidate, KirasyncError)


def test_documentation_exists():
    assert (ROOT / "SECURITY.md").is_file()
    assert (ROOT / "mkdocs.yml").is_file()
    assert (ROOT / "docs" / "index.md").is_file()
    assert (ROOT / "docs" / "cookbook.md").is_file()
    assert sorted(p.name for p in (ROOT / "docs").glob("*.md")) == ["cookbook.md", "index.md"]
