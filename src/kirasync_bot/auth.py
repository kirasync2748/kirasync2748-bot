"""Reusable GitHub App authentication.

Implements the documented App flow only:

1. sign a short-lived RS256 JWT with the App's private key (``iat`` 60s in the
   past, ``exp`` at most 10 minutes out),
2. exchange it for a short-lived installation access token, optionally scoped
   to specific repositories and permissions,
3. cache tokens until just before they expire.

No personal access token is used anywhere.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import jwt
from cryptography.exceptions import UnsupportedAlgorithm

from .audit import AuditLogger
from .client import DEFAULT_API_URL, GitHubClient
from .config import AppCredentials
from .errors import (
    AuthenticationError,
    ConfigurationError,
    GitHubAPIError,
    InstallationNotFoundError,
)

JWT_ALGORITHM = "RS256"
JWT_LIFETIME_SECONDS = 540  # GitHub rejects an exp more than 10 minutes out.
JWT_CLOCK_SKEW_SECONDS = 60  # Recommended by GitHub to absorb clock drift.
JWT_REFRESH_MARGIN_SECONDS = 120
TOKEN_REFRESH_SKEW_SECONDS = 120
MAX_SCOPED_REPOSITORIES = 500


def build_jwt(
    credentials: AppCredentials,
    *,
    now: float | None = None,
    lifetime: int = JWT_LIFETIME_SECONDS,
    skew: int = JWT_CLOCK_SKEW_SECONDS,
) -> str:
    """Sign a GitHub App JWT with the documented claims."""
    if lifetime <= 0:
        raise ValueError("JWT lifetime must be positive")
    if skew < 0:
        raise ValueError("JWT skew must be non-negative")
    if lifetime + skew > 600:
        raise ValueError("JWT lifetime plus skew must not exceed GitHub's 10 minute limit")
    issued_at = int(time.time() if now is None else now)
    claims = {
        "iat": issued_at - skew,
        "exp": issued_at + lifetime,
        "iss": credentials.issuer,
    }
    try:
        return jwt.encode(claims, credentials.private_key, algorithm=JWT_ALGORITHM)
    except (jwt.PyJWTError, ValueError, TypeError, UnsupportedAlgorithm) as exc:
        raise ConfigurationError(
            "Could not sign the GitHub App JWT with the configured private key. "
            "Check that KIRASYNC_PRIVATE_KEY is a valid RSA PEM private key."
        ) from exc


@dataclass(frozen=True, slots=True)
class InstallationToken:
    """A short-lived installation access token. Never printable."""

    token: str = field(repr=False)
    expires_at: datetime
    installation_id: int
    permissions: Mapping[str, str] = field(default_factory=dict)
    repository_selection: str = "all"
    repositories: tuple[str, ...] = ()

    def __repr__(self) -> str:
        return (
            f"InstallationToken(installation_id={self.installation_id}, "
            f"expires_at={self.expires_at.isoformat()}, token=***)"
        )

    __str__ = __repr__

    def is_expired(
        self, *, now: datetime | None = None, skew: int = TOKEN_REFRESH_SKEW_SECONDS
    ) -> bool:
        current = now or datetime.now(UTC)
        return current + timedelta(seconds=skew) >= self.expires_at


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class AppAuthenticator:
    """App-level authentication: JWTs and installation access tokens."""

    def __init__(
        self,
        credentials: AppCredentials,
        *,
        base_url: str = DEFAULT_API_URL,
        transport: Any | None = None,
        clock: Callable[[], float] = time.time,
        audit: AuditLogger | None = None,
    ) -> None:
        self._credentials = credentials
        self._clock = clock
        self._audit = audit
        self._jwt_lock = threading.Lock()
        self._jwt_cache: tuple[str, float] | None = None
        self._base_url = base_url
        self._transport = transport
        self._client = GitHubClient(
            base_url=base_url,
            transport=transport,
            token_provider=self.jwt,
        )

    @property
    def credentials(self) -> AppCredentials:
        return self._credentials

    @property
    def client(self) -> GitHubClient:
        """Client authenticated with the App JWT."""
        return self._client

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def transport(self) -> Any | None:
        return self._transport

    def close(self) -> None:
        self._client.close()

    def jwt(self) -> str:
        """Return a cached or freshly signed App JWT."""
        with self._jwt_lock:
            now = self._clock()
            if self._jwt_cache is not None and self._jwt_cache[1] > now:
                return self._jwt_cache[0]
            token = build_jwt(self._credentials, now=now)
            self._jwt_cache = (
                token,
                now + JWT_LIFETIME_SECONDS - JWT_REFRESH_MARGIN_SECONDS,
            )
            if self._audit is not None:
                self._audit.event("auth.jwt.created", expires_in=JWT_LIFETIME_SECONDS)
            return token

    def app(self) -> Mapping[str, Any]:
        """Return the authenticated App's own record (``GET /app``)."""
        payload = self.client.get("/app")
        if not isinstance(payload, Mapping):
            raise AuthenticationError("GitHub returned an unexpected payload for GET /app")
        return payload

    def installation_id_for_repository(self, owner: str, repository: str) -> int:
        path = f"/repos/{quote(owner, safe='')}/{quote(repository, safe='')}/installation"
        try:
            payload = self.client.get(path)
        except GitHubAPIError as exc:
            if exc.status == 404:
                raise InstallationNotFoundError(owner, repository) from exc
            raise
        return int(payload["id"])

    def installation_id_for_user(self, login: str) -> int:
        path = f"/users/{quote(login, safe='')}/installation"
        try:
            payload = self.client.get(path)
        except GitHubAPIError as exc:
            if exc.status == 404:
                raise InstallationNotFoundError(login) from exc
            raise
        return int(payload["id"])

    def create_installation_token(
        self,
        installation_id: int,
        *,
        repositories: Sequence[str] | None = None,
        permissions: Mapping[str, str] | None = None,
    ) -> InstallationToken:
        """Mint a short-lived token, narrowed to the given repositories/permissions."""
        body: dict[str, Any] = {}
        scoped_names: list[str] = []
        if repositories is not None:
            scoped_names = list(dict.fromkeys(repositories))
            if not scoped_names:
                raise ValueError(
                    "repositories must contain at least one name (or pass None for all)"
                )
            if len(scoped_names) > MAX_SCOPED_REPOSITORIES:
                raise ValueError(
                    f"An installation token can be scoped to at most "
                    f"{MAX_SCOPED_REPOSITORIES} repositories"
                )
            body["repositories"] = scoped_names
        if permissions:
            body["permissions"] = dict(permissions)

        try:
            payload = self.client.post(
                f"/app/installations/{installation_id}/access_tokens", json_body=body
            )
        except GitHubAPIError as exc:
            if exc.status in {401, 403}:
                raise AuthenticationError(
                    f"GitHub rejected the installation token request for installation "
                    f"{installation_id}: {exc.message}"
                ) from exc
            if exc.status == 404:
                raise InstallationNotFoundError(str(installation_id)) from exc
            raise

        token = InstallationToken(
            token=str(payload["token"]),
            expires_at=_parse_timestamp(str(payload["expires_at"])),
            installation_id=installation_id,
            permissions=dict(payload.get("permissions") or {}),
            repository_selection=str(payload.get("repository_selection") or "all"),
            repositories=tuple(
                str(repo["name"])
                for repo in (payload.get("repositories") or [])
                if isinstance(repo, Mapping) and repo.get("name")
            ),
        )
        if self._audit is not None:
            self._audit.event(
                "auth.token.issued",
                installation_id=installation_id,
                repositories=scoped_names,
                permissions=dict(permissions or {}),
                expires_at=token.expires_at.isoformat(),
            )
        return token


class InstallationTokenProvider:
    """Caches installation tokens per (installation, scope) until they expire."""

    def __init__(
        self,
        authenticator: AppAuthenticator,
        *,
        clock: Callable[[], float] = time.time,
        audit: AuditLogger | None = None,
    ) -> None:
        self._authenticator = authenticator
        self._clock = clock
        self._audit = audit
        self._lock = threading.Lock()
        self._cache: dict[tuple[Any, ...], InstallationToken] = {}

    @staticmethod
    def _cache_key(
        installation_id: int,
        repositories: Sequence[str] | None,
        permissions: Mapping[str, str] | None,
    ) -> tuple[Any, ...]:
        normalized_repos = (
            tuple(sorted({name.lower() for name in repositories}))
            if repositories is not None
            else None
        )
        return (
            installation_id,
            normalized_repos,
            tuple(sorted((permissions or {}).items())) or None,
        )

    def get(
        self,
        installation_id: int,
        *,
        repositories: Sequence[str] | None = None,
        permissions: Mapping[str, str] | None = None,
    ) -> InstallationToken:
        key = self._cache_key(installation_id, repositories, permissions)
        now = datetime.fromtimestamp(self._clock(), UTC)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None and not cached.is_expired(now=now):
                return cached
            token = self._authenticator.create_installation_token(
                installation_id, repositories=repositories, permissions=permissions
            )
            self._cache[key] = token
            return token

    def _invalidate_if_matches(
        self,
        key: tuple[Any, ...],
        failed_token: str,
    ) -> bool:
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None and cached.token == failed_token:
                del self._cache[key]
                return True
            return False

    def client(
        self,
        installation_id: int,
        *,
        repositories: Sequence[str] | None = None,
        permissions: Mapping[str, str] | None = None,
    ) -> GitHubClient:
        """Return a client authenticated as this installation, with the given scope."""
        key = self._cache_key(installation_id, repositories, permissions)
        return GitHubClient(
            base_url=self._authenticator.base_url,
            transport=self._authenticator.transport,
            token_provider=lambda: (
                self.get(installation_id, repositories=repositories, permissions=permissions).token
            ),
            on_unauthorized=lambda failed: self._invalidate_if_matches(key, failed),
        )

    def invalidate(self, installation_id: int | None = None) -> None:
        with self._lock:
            if installation_id is None:
                self._cache.clear()
                return
            for key in [k for k in self._cache if k[0] == installation_id]:
                del self._cache[key]
