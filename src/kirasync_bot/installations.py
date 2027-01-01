"""Installation management.

An installation is the link between the App and an account (here: the
personal account kirasync2748). This module lists installations, resolves the
one that owns a repository, and refuses to work with suspended ones.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .audit import AuditLogger
from .auth import AppAuthenticator, InstallationToken
from .errors import InstallationSuspendedError

_PERMISSION_ORDER = {"read": 1, "write": 2, "admin": 3}


@dataclass(frozen=True, slots=True)
class Installation:
    """A GitHub App installation."""

    id: int
    account_login: str
    account_id: int
    account_type: str
    target_type: str
    repository_selection: str
    permissions: Mapping[str, str]
    suspended: bool

    @classmethod
    def from_api(cls, payload: Mapping[str, Any]) -> Installation:
        account = payload.get("account") or {}
        return cls(
            id=int(payload["id"]),
            account_login=str(account.get("login") or ""),
            account_id=int(account.get("id") or 0),
            account_type=str(account.get("type") or ""),
            target_type=str(payload.get("target_type") or ""),
            repository_selection=str(payload.get("repository_selection") or "selected"),
            permissions={str(k): str(v) for k, v in (payload.get("permissions") or {}).items()},
            suspended=bool(payload.get("suspended_at")),
        )

    def has_permission(self, permission: str, level: str = "write") -> bool:
        if level not in _PERMISSION_ORDER:
            raise ValueError(f"unsupported permission level {level!r}")
        granted = self.permissions.get(permission)
        if granted is None:
            return False
        return _PERMISSION_ORDER.get(granted, 0) >= _PERMISSION_ORDER[level]

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "account": self.account_login,
            "repository_selection": self.repository_selection,
            "permissions": dict(self.permissions),
            "suspended": self.suspended,
        }


class InstallationManager:
    """Read-only view of this App's installations."""

    def __init__(
        self,
        authenticator: AppAuthenticator,
        *,
        audit: AuditLogger | None = None,
    ) -> None:
        self._authenticator = authenticator
        self._audit = audit
        self._lock = threading.Lock()
        self._cache: dict[int, Installation] = {}

    def list(self) -> list[Installation]:
        payloads = self._authenticator.client.paginate("/app/installations")
        installations = [Installation.from_api(item) for item in payloads]
        with self._lock:
            for installation in installations:
                self._cache[installation.id] = installation
        if self._audit is not None:
            self._audit.event(
                "installation.listed",
                count=len(installations),
                installations=[item.id for item in installations],
            )
        return installations

    def get(self, installation_id: int, *, refresh: bool = False) -> Installation:
        with self._lock:
            if not refresh and installation_id in self._cache:
                return self._cache[installation_id]
        payload = self._authenticator.client.get(f"/app/installations/{installation_id}")
        installation = Installation.from_api(payload)
        with self._lock:
            self._cache[installation.id] = installation
        return installation

    def for_repository(self, owner: str, repository: str) -> Installation:
        installation_id = self._authenticator.installation_id_for_repository(owner, repository)
        installation = self.get(installation_id)
        if self._audit is not None:
            self._audit.event(
                "installation.resolved",
                repository=f"{owner}/{repository}",
                installation_id=installation.id,
                account=installation.account_login,
            )
        return installation

    def for_user(self, login: str) -> Installation:
        installation_id = self._authenticator.installation_id_for_user(login)
        return self.get(installation_id)

    @staticmethod
    def require_active(installation: Installation) -> Installation:
        if installation.suspended:
            raise InstallationSuspendedError(installation.id)
        return installation

    def active_for_repository(self, owner: str, repository: str) -> Installation:
        return self.require_active(self.for_repository(owner, repository))

    def token(
        self,
        installation_id: int,
        *,
        repositories: Sequence[str] | None = None,
        permissions: Mapping[str, str] | None = None,
    ) -> InstallationToken:
        self.require_active(self.get(installation_id))
        return self._authenticator.create_installation_token(
            installation_id, repositories=repositories, permissions=permissions
        )
