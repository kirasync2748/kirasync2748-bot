"""Repository discovery and write-access checks."""

from __future__ import annotations

import pytest

from kirasync_bot.errors import RepositoryAccessError

pytestmark = pytest.mark.usefixtures("app")


def test_list_repositories_for_an_installation(app):
    repositories = app.repositories.list(42)

    assert [repo.full_name for repo in repositories] == ["kirasync2748/demo"]
    assert repositories[0].default_branch == "main"
    assert repositories[0].can_push


def test_repository_listing_is_paginated(app_factory, fake):
    fake.add_repository("kirasync2748/second")
    fake.max_page_size = 1

    repositories = app_factory().repositories.list(42)

    assert sorted(repo.full_name for repo in repositories) == [
        "kirasync2748/demo",
        "kirasync2748/second",
    ]


def test_repository_default_branch_is_resolved(app, fake):
    fake.add_repository("kirasync2748/trunk-repo", default_branch="trunk")

    repository = app.repositories.get(42, "kirasync2748", "trunk-repo")

    assert repository.default_branch == "trunk"


def test_repo_with_push_false_is_still_writable_when_token_has_contents_write(app, fake):
    fake.add_repository("kirasync2748/app-token-repo", push=False)
    installation = app.installations.get(42)

    repository = app.repositories.require_writable(installation, "kirasync2748", "app-token-repo")

    assert repository.full_name == "kirasync2748/app-token-repo"
    assert repository.can_push is False


def test_repo_without_permissions_field_is_writable_when_token_has_contents_write(app, fake):
    fake.add_repository("kirasync2748/no-perms-field")
    fake.repositories["kirasync2748/no-perms-field"].pop("permissions", None)
    installation = app.installations.get(42)

    repository = app.repositories.require_writable(installation, "kirasync2748", "no-perms-field")

    assert repository.full_name == "kirasync2748/no-perms-field"


def test_token_without_contents_write_is_rejected(app, fake, monkeypatch):
    from kirasync_bot.auth import InstallationToken

    installation = app.installations.get(42)
    original_create = app.authenticator.create_installation_token

    def read_only_token(*args, **kwargs):
        token = original_create(*args, **kwargs)
        return InstallationToken(
            token=token.token,
            expires_at=token.expires_at,
            installation_id=token.installation_id,
            permissions={"contents": "read", "metadata": "read"},
            repository_selection=token.repository_selection,
            repositories=token.repositories,
        )

    monkeypatch.setattr(app.authenticator, "create_installation_token", read_only_token)

    with pytest.raises(RepositoryAccessError, match="has 'read' access"):
        app.repositories.require_writable(installation, "kirasync2748", "demo")


def test_archived_repository_is_rejected(app, fake):
    fake.add_repository("kirasync2748/archived", archived=True)
    installation = app.installations.get(42)

    with pytest.raises(RepositoryAccessError, match="archived"):
        app.repositories.require_writable(installation, "kirasync2748", "archived")


def test_repository_outside_the_installation_is_reported(app):
    with pytest.raises(RepositoryAccessError, match="not accessible to installation"):
        app.repositories.get(42, "kirasync2748", "ghost-repo")


def test_writable_repository_is_returned(app):
    installation = app.installations.get(42)

    repository = app.repositories.require_writable(installation, "kirasync2748", "demo")

    assert repository.full_name == "kirasync2748/demo"
