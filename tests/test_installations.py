"""Installation management."""

from __future__ import annotations

import pytest

from kirasync_bot.errors import InstallationSuspendedError, RepositoryAccessError

pytestmark = pytest.mark.usefixtures("app")


def test_list_installations(app, fake):
    installations = app.installations.list()

    assert [item.id for item in installations] == [42]
    assert installations[0].account_login == "kirasync2748"
    assert installations[0].repository_selection == "all"
    assert installations[0].has_permission("contents", "write")


def test_installation_lookup_by_repository(app, fake):
    installation = app.installations.for_repository("kirasync2748", "demo")

    assert installation.id == 42


def test_installation_lookup_by_account(app):
    installation = app.installations.for_user("kirasync2748")

    assert installation.id == 42


def test_manager_mints_an_installation_token(app):
    token = app.installations.token(42, repositories=["demo"])

    assert token.installation_id == 42
    assert token.token.startswith("ghs_")


def test_installations_are_paginated(app_factory, fake):
    fake.add_installation(43, account="kirasync2748")
    fake.max_page_size = 1

    installations = app_factory().installations.list()

    assert sorted(item.id for item in installations) == [42, 43]


def test_suspended_installation_blocks_work(app, fake):
    fake.add_installation(77, suspended=True)
    fake.add_repository("kirasync2748/paused", installation_id=77)

    with pytest.raises(InstallationSuspendedError, match="suspended"):
        app.installations.active_for_repository("kirasync2748", "paused")


def test_installation_without_contents_write_cannot_commit(app, fake):
    fake.add_installation(55, contents_permission="read")
    fake.add_repository("kirasync2748/readonly", installation_id=55)
    installation = app.installations.get(55)

    with pytest.raises(RepositoryAccessError, match="Contents: Read and write"):
        app.repositories.require_writable(installation, "kirasync2748", "readonly")


def test_permission_levels_are_compared_not_just_presence():
    from kirasync_bot.installations import Installation

    installation = Installation(
        id=1,
        account_login="kirasync2748",
        account_id=1,
        account_type="User",
        target_type="User",
        repository_selection="all",
        permissions={"contents": "read"},
        suspended=False,
    )

    assert installation.has_permission("contents", "read")
    assert not installation.has_permission("contents", "write")
    assert not installation.has_permission("issues", "read")


def test_unknown_permission_level_raises_value_error():
    from kirasync_bot.installations import Installation

    installation = Installation(
        id=1,
        account_login="kirasync2748",
        account_id=1,
        account_type="User",
        target_type="User",
        repository_selection="all",
        permissions={"contents": "write"},
        suspended=False,
    )

    with pytest.raises(ValueError, match="unsupported permission level"):
        installation.has_permission("contents", "owner")
