"""The facade: environment loading and context management."""

from __future__ import annotations

import httpx

from kirasync_bot import AuditLogger, GitHubApp


def test_context_manager_returns_the_same_instance(app):
    with app as entered:
        assert entered is app


def test_from_env_builds_settings(monkeypatch, rsa_private_key_pem, fake):
    monkeypatch.setenv("KIRASYNC_APP_ID", str(fake.app_id))
    monkeypatch.setenv("KIRASYNC_PRIVATE_KEY", rsa_private_key_pem)
    monkeypatch.setenv("KIRASYNC_IDENTITY_TOKEN", "test-user-token")

    instance = GitHubApp.from_env(
        transport=httpx.MockTransport(fake.handler),
        audit=AuditLogger(enabled=False),
    )
    try:
        assert instance.settings.credentials.app_id == fake.app_id
        assert instance.settings.api_url == "https://api.github.com"
        assert instance._identity_token == "test-user-token"
    finally:
        instance.close()


def test_invalid_max_commit_attempts_fails_fast(rsa_private_key_pem):
    import pytest

    from kirasync_bot import AppCredentials, Settings

    settings = Settings(
        credentials=AppCredentials(app_id=1, private_key=rsa_private_key_pem),
        api_url="https://api.github.com",
    )
    with pytest.raises(ValueError, match="at least 1"):
        GitHubApp(settings, max_commit_attempts=0)


def test_identity_refresh_clears_cached_committer(app):
    first = app.committer
    app.identity(refresh=True)
    assert app.committer is not first


def test_doctor_warns_when_not_installed(app, fake):
    fake.installations.clear()
    report = app.doctor()

    assert any("not installed" in warning for warning in report["warnings"])


def test_doctor_warns_on_slug_mismatch(rsa_private_key_pem, fake):
    from kirasync_bot import AppCredentials, Settings

    def handler(request: httpx.Request) -> httpx.Response:
        from urllib.parse import unquote

        if unquote(request.url.path) == "/users/other-slug[bot]":
            return httpx.Response(200, json={"id": 777, "login": "other-slug[bot]", "type": "Bot"})
        return fake.handler(request)

    settings = Settings(
        credentials=AppCredentials(
            app_id=fake.app_id, private_key=rsa_private_key_pem, app_slug="other-slug"
        ),
        api_url="https://api.github.com",
    )
    with GitHubApp(
        settings,
        transport=httpx.MockTransport(handler),
        audit=AuditLogger(enabled=False),
    ) as instance:
        report = instance.doctor()

    assert any("KIRASYNC_APP_SLUG" in warning for warning in report["warnings"])


def test_doctor_warns_on_suspended_and_readonly_installations(app, fake):
    fake.add_installation(99, suspended=True, contents_permission="read")

    report = app.doctor()

    assert any("suspended" in warning for warning in report["warnings"])
    assert any("Contents: Read and write" in warning for warning in report["warnings"])
