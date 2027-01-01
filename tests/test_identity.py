"""Bot identity resolution and matching."""

from __future__ import annotations

import pytest

from kirasync_bot import BotIdentity, resolve_bot_identity
from kirasync_bot.errors import AuthenticationError

pytestmark = pytest.mark.usefixtures("app")


def test_identity_uses_the_bot_login_and_noreply_email(app, fake):
    identity = app.identity()

    assert identity.login == "kirasync2748[bot]"
    assert identity.user_id == fake.bot_user_id
    assert identity.email == (f"{fake.bot_user_id}+kirasync2748[bot]@users.noreply.github.com")


def test_bot_lookup_percent_encodes_the_bot_login(app, fake):
    app.identity()

    assert any(call["raw_path"] == "/users/kirasync2748%5Bbot%5D" for call in fake.calls)


def test_bot_lookup_uses_separate_authenticated_identity_token(app, fake):
    app.identity()

    app_calls = [call for call in fake.calls if call["path"] == "/app"]
    user_calls = [call for call in fake.calls if call["raw_path"] == "/users/kirasync2748%5Bbot%5D"]
    assert app_calls and all(call["authorization"].startswith("Bearer ") for call in app_calls)
    assert user_calls
    assert all(call["authorization"] == "Bearer test-identity-token" for call in user_calls)


def test_jwt_client_is_rejected_for_bot_user_lookup(app):
    with pytest.raises(AuthenticationError, match="HTTP 401"):
        resolve_bot_identity(app.authenticator.client, app_slug="kirasync2748")


def test_resolve_bot_identity_uses_separate_user_client():
    seen: list[tuple[str, str]] = []

    class AppClient:
        def get(self, path: str) -> dict:
            seen.append(("app", path))
            return {"slug": "kirasync2748"}

    class UserClient:
        def get(self, path: str) -> dict:
            seen.append(("user", path))
            return {"id": 42, "login": "kirasync2748[bot]", "type": "Bot"}

    identity = resolve_bot_identity(AppClient(), user_client=UserClient())

    assert identity.user_id == 42
    assert seen == [("app", "/app"), ("user", "/users/kirasync2748%5Bbot%5D")]


def test_identity_is_cached_between_calls(app, fake):
    app.identity()
    first_count = len([call for call in fake.calls if call["path"].startswith("/users/")])
    app.identity()

    assert len([call for call in fake.calls if call["path"].startswith("/users/")]) == first_count


def test_non_bot_accounts_are_rejected():
    class Client:
        def get(self, path: str) -> dict:
            return {"id": 7, "login": "someone[bot]", "type": "User"}

    with pytest.raises(AuthenticationError, match="not a bot"):
        resolve_bot_identity(Client(), app_slug="someone")


def test_identity_name_is_the_login():
    identity = BotIdentity(login="kirasync2748[bot]", user_id=1, app_slug="kirasync2748")

    assert identity.name == "kirasync2748[bot]"


def test_missing_app_slug_is_rejected():
    class Client:
        def get(self, path: str) -> dict:
            return {}

    with pytest.raises(AuthenticationError, match="Could not determine"):
        resolve_bot_identity(Client())


def test_unexpected_payload_is_rejected():
    class Client:
        def get(self, path: str) -> list:
            return []

    with pytest.raises(AuthenticationError, match="unexpected payload"):
        resolve_bot_identity(Client(), app_slug="someone")


def test_missing_user_id_is_rejected():
    class Client:
        def get(self, path: str) -> dict:
            return {"login": "someone[bot]", "type": "Bot"}

    with pytest.raises(AuthenticationError, match="numeric user id"):
        resolve_bot_identity(Client(), app_slug="someone")


def test_matching_accepts_the_bot_email_or_name():
    identity = BotIdentity(login="kirasync2748[bot]", user_id=1, app_slug="kirasync2748")

    assert identity.matches({"name": "kirasync2748[bot]", "email": "anything@example.com"})
    assert identity.matches(
        {"name": "Build Bot", "email": "1+kirasync2748[bot]@users.noreply.github.com"}
    )
    assert not identity.matches({"name": "Human", "email": "human@example.com"})
    assert not identity.matches(None)


def test_identity_serialises_for_logs(app):
    payload = app.identity().as_dict()

    assert payload["login"] == "kirasync2748[bot]"
    assert set(payload) == {"login", "user_id", "email"}


@pytest.mark.parametrize("bad_id", [True, False, 0, -5])
def test_invalid_user_id_is_rejected(bad_id):
    class Client:
        def get(self, path: str) -> dict:
            return {"id": bad_id, "login": "someone[bot]", "type": "Bot"}

    with pytest.raises(AuthenticationError, match="numeric user id"):
        resolve_bot_identity(Client(), app_slug="someone")
