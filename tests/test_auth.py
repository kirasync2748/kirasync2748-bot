"""Authentication: JWTs, installation tokens, caching and scoping."""

from __future__ import annotations

import jwt
import pytest

from kirasync_bot import AppCredentials, build_jwt
from kirasync_bot.errors import GitHubAPIError, InstallationNotFoundError

pytestmark = pytest.mark.usefixtures("app")


def test_jwt_uses_the_documented_claims(app, fake, rsa_public_key_pem):
    token = app.authenticator.jwt()

    assert jwt.get_unverified_header(token)["alg"] == "RS256"
    claims = jwt.decode(token, rsa_public_key_pem, algorithms=["RS256"])
    assert claims["iss"] == str(fake.app_id)
    assert claims["iat"] < claims["exp"]
    assert claims["exp"] - claims["iat"] <= 600


def test_jwt_is_reused_while_valid(app):
    assert app.authenticator.jwt() == app.authenticator.jwt()


def test_jwt_is_reissued_after_its_lifetime(app_factory, clock):
    instance = app_factory(clock=clock)
    first = instance.authenticator.jwt()

    clock.advance(500)

    assert instance.authenticator.jwt() != first


def test_jwt_lifetime_cannot_exceed_the_github_limit(rsa_private_key_pem):
    credentials = AppCredentials(app_id=1, private_key=rsa_private_key_pem)

    with pytest.raises(ValueError):
        build_jwt(credentials, lifetime=600, skew=60)


def test_installation_token_is_scoped_to_the_repository(app, fake):
    app.tokens.get(42, repositories=["demo"])

    assert fake.token_requests[-1] == {
        "installation_id": 42,
        "repositories": ["demo"],
        "permissions": None,
    }


def test_installation_token_is_cached_until_it_expires(app_factory, fake, clock):
    instance = app_factory(clock=clock)

    instance.tokens.get(42, repositories=["demo"])
    instance.tokens.get(42, repositories=["demo"])
    assert len(fake.token_requests) == 1

    clock.advance(3500)  # tokens live one hour; the provider refreshes with a skew
    instance.tokens.get(42, repositories=["demo"])
    assert len(fake.token_requests) == 2


def test_different_scopes_use_different_tokens(app, fake):
    app.tokens.get(42, repositories=["demo"])
    app.tokens.get(42)

    assert len(fake.token_requests) == 2


def test_token_repr_never_contains_the_secret(app):
    token = app.tokens.get(42)

    assert token.token.startswith("ghs_")
    assert token.token not in repr(token)
    assert token.token not in str(token)


def test_scoped_token_cannot_reach_another_repository(app, fake):
    fake.add_repository("kirasync2748/other")
    scoped = app.tokens.client(42, repositories=["demo"])
    try:
        with pytest.raises(GitHubAPIError) as exc:
            scoped.get("/repos/kirasync2748/other")
    finally:
        scoped.close()

    assert exc.value.status == 403


def test_requested_permissions_are_forwarded(app, fake):
    app.tokens.get(42, repositories=["demo"], permissions={"contents": "read"})

    assert fake.token_requests[-1]["permissions"] == {"contents": "read"}


def test_token_scope_is_capped_at_the_documented_limit(app):
    with pytest.raises(ValueError, match="500"):
        app.tokens.get(42, repositories=[f"repo{index}" for index in range(501)])


def test_missing_installation_is_reported_clearly(app):
    with pytest.raises(InstallationNotFoundError) as exc:
        app.installations.for_repository("kirasync2748", "not-installed")

    assert "not-installed" in str(exc.value)
    assert "Install the App" in str(exc.value)


def test_missing_installation_is_reported_for_an_account(app):
    with pytest.raises(InstallationNotFoundError):
        app.authenticator.installation_id_for_user("nobody")


def test_unknown_installation_token_request_is_reported(app):
    with pytest.raises(InstallationNotFoundError):
        app.authenticator.create_installation_token(999)


def test_invalidate_clears_cached_tokens(app, fake):
    app.tokens.get(42, repositories=["demo"])
    app.tokens.invalidate(42)
    app.tokens.get(42, repositories=["demo"])

    assert len(fake.token_requests) == 2


def test_jwt_rejects_non_positive_lifetime_and_negative_skew(rsa_private_key_pem):
    credentials = AppCredentials(app_id=1, private_key=rsa_private_key_pem)

    with pytest.raises(ValueError, match="positive"):
        build_jwt(credentials, lifetime=0)
    with pytest.raises(ValueError, match="non-negative"):
        build_jwt(credentials, skew=-1)


def test_invalid_pem_body_raises_configuration_error():
    from kirasync_bot.errors import ConfigurationError

    credentials = AppCredentials(app_id=1, private_key="-----BEGIN PRIVATE KEY-----\nbad\n")

    with pytest.raises(ConfigurationError, match="Could not sign"):
        build_jwt(credentials)


def test_empty_repositories_list_is_rejected(app):
    with pytest.raises(ValueError, match="at least one name"):
        app.tokens.get(42, repositories=[])


def test_cache_key_normalizes_repository_case_and_duplicates(app, fake):
    first = app.tokens.get(42, repositories=["demo", "demo"])
    second = app.tokens.get(42, repositories=["Demo"])

    assert first.token == second.token
    assert len(fake.token_requests) == 1
    assert fake.token_requests[0]["repositories"] == ["demo"]


def test_client_refreshes_revoked_cached_token_on_401(rsa_private_key_pem, fake):
    import httpx

    from kirasync_bot import AppCredentials, AuditLogger, GitHubApp, Settings

    revoked: set[str] = set()

    def handler(request: httpx.Request) -> httpx.Response:
        token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if token in revoked:
            return httpx.Response(401, json={"message": "Bad credentials"})
        return fake.handler(request)

    settings = Settings(
        credentials=AppCredentials(app_id=fake.app_id, private_key=rsa_private_key_pem),
        api_url="https://api.github.com",
    )
    with GitHubApp(
        settings,
        transport=httpx.MockTransport(handler),
        audit=AuditLogger(enabled=False),
    ) as instance:
        stale = instance.tokens.get(42, repositories=["demo"])
        revoked.add(stale.token)

        client = instance.tokens.client(42, repositories=["demo"])
        try:
            payload = client.get("/repos/kirasync2748/demo")
        finally:
            client.close()

    assert payload["full_name"] == "kirasync2748/demo"
    assert len(fake.token_requests) == 2
