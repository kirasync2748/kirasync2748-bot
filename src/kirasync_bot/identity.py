"""Resolve the App's bot user identity.

GitHub App bot accounts are ``<slug>[bot]`` users. Their commit email follows
the platform-wide noreply format ``<user id>+<login>@users.noreply.github.com``,
where the user id comes from the user record, not from the App ID.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from .client import GitHubClient
from .errors import AuthenticationError, GitHubAPIError

NOREPLY_DOMAIN = "users.noreply.github.com"
BOT_SUFFIX = "[bot]"


@dataclass(frozen=True, slots=True)
class BotIdentity:
    """The verified commit identity used by the App."""

    login: str
    user_id: int
    app_slug: str

    @property
    def name(self) -> str:
        return self.login

    @property
    def email(self) -> str:
        return f"{self.user_id}+{self.login}@{NOREPLY_DOMAIN}"

    def matches(self, git_identity: Mapping[str, Any] | None) -> bool:
        """True when a git author/committer block describes this bot."""
        if not git_identity:
            return False
        email = str(git_identity.get("email") or "").strip().lower()
        name = str(git_identity.get("name") or "").strip()
        return email == self.email.lower() or name == self.login

    def as_dict(self) -> dict[str, Any]:
        return {"login": self.login, "user_id": self.user_id, "email": self.email}


def bot_login(app_slug: str) -> str:
    return f"{app_slug}{BOT_SUFFIX}"


def resolve_bot_identity(
    client: GitHubClient,
    *,
    app_slug: str | None = None,
    user_client: GitHubClient | None = None,
) -> BotIdentity:
    """Look up the bot user for this App via the public user record.

    GitHub accepts an App JWT on ``GET /app`` to discover the App slug, but
    rejects App JWTs on ``GET /users/{login}``. Pass a separately
    authenticated user client as ``user_client`` when ``client`` authenticates
    with an App JWT; this also avoids GitHub's low unauthenticated rate limit.
    """
    slug = app_slug
    if not slug:
        app = client.get("/app") or {}
        slug = str(app.get("slug") or "")
    if not slug:
        raise AuthenticationError("Could not determine the App slug; set KIRASYNC_APP_SLUG.")

    login = bot_login(slug)
    lookup_client = client if user_client is None else user_client
    try:
        payload = lookup_client.get(f"/users/{quote(login, safe='')}")
    except GitHubAPIError as exc:
        raise AuthenticationError(f"Could not resolve the bot user {login}: {exc}") from exc

    if not isinstance(payload, Mapping):
        raise AuthenticationError(f"GitHub returned an unexpected payload for {login}.")
    if str(payload.get("type") or "") != "Bot":
        raise AuthenticationError(f"{login} is not a bot account; refusing to use it as identity.")

    resolved_login = str(payload.get("login") or login)
    if not resolved_login.endswith(BOT_SUFFIX):
        raise AuthenticationError(f"Resolved login {resolved_login} is not a bot login.")

    user_id = payload.get("id")
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise AuthenticationError(f"GitHub returned no numeric user id for {resolved_login}.")

    return BotIdentity(login=resolved_login, user_id=user_id, app_slug=slug)
