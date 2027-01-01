"""Repository access module.

Answers the questions automation always needs before touching a branch: which
repositories can this installation see, what is the default branch, and may we
actually write to it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from .audit import AuditLogger
from .auth import InstallationTokenProvider
from .errors import GitHubAPIError, RepositoryAccessError
from .installations import Installation


@dataclass(frozen=True, slots=True)
class Repository:
    """A repository visible to an installation."""

    id: int
    full_name: str
    owner: str
    name: str
    default_branch: str
    private: bool
    archived: bool
    permissions: Mapping[str, bool]

    @classmethod
    def from_api(cls, payload: Mapping[str, Any]) -> Repository:
        owner = payload.get("owner") or {}
        name = str(payload.get("name") or "")
        return cls(
            id=int(payload["id"]),
            full_name=str(payload.get("full_name") or ""),
            owner=str(owner.get("login") or ""),
            name=name,
            default_branch=str(payload.get("default_branch") or "main"),
            private=bool(payload.get("private")),
            archived=bool(payload.get("archived")),
            permissions={str(k): bool(v) for k, v in (payload.get("permissions") or {}).items()},
        )

    @property
    def can_push(self) -> bool:
        """True when the API payload reports ``permissions.push``.

        Note: GitHub may report ``permissions.push`` as ``False`` or omit it
        when authenticating with a GitHub App installation access token even
        when the token has ``contents: write``.
        """
        return bool(self.permissions.get("push"))

    def as_dict(self) -> dict[str, Any]:
        return {
            "full_name": self.full_name,
            "default_branch": self.default_branch,
            "private": self.private,
            "archived": self.archived,
            "can_push": self.can_push,
        }


class RepositoryAccess:
    """Repository discovery and write-access checks for an installation."""

    def __init__(
        self,
        *,
        tokens: InstallationTokenProvider,
        audit: AuditLogger | None = None,
    ) -> None:
        self._tokens = tokens
        self._audit = audit

    def list(self, installation_id: int) -> list[Repository]:
        """Every repository this installation was granted access to."""
        client = self._tokens.client(installation_id)
        try:
            payloads = client.paginate("/installation/repositories", key="repositories")
            return [Repository.from_api(item) for item in payloads]
        finally:
            client.close()

    def get(self, installation_id: int, owner: str, name: str) -> Repository:
        client = self._tokens.client(installation_id, repositories=[name])
        try:
            payload = client.get(f"/repos/{quote(owner, safe='')}/{quote(name, safe='')}")
        except GitHubAPIError as exc:
            # 404: not visible to this installation. 422: GitHub refused to mint a
            # token scoped to a repository the installation cannot reach.
            if exc.status in {404, 422}:
                raise RepositoryAccessError(
                    f"{owner}/{name} is not accessible to installation {installation_id} "
                    f"({exc.message}). Add the repository to the installation, or grant "
                    "access to all repositories."
                ) from exc
            raise
        finally:
            client.close()
        return Repository.from_api(payload)

    def require_writable(self, installation: Installation, owner: str, name: str) -> Repository:
        """Return the repository, or raise if the installation cannot push to it."""
        if not installation.has_permission("contents", "write"):
            granted = installation.permissions.get("contents", "none")
            raise RepositoryAccessError(
                f"Installation {installation.id} has '{granted}' access to repository contents. "
                "Grant 'Contents: Read and write' on the App and re-approve the installation."
            )
        repository = self.get(installation.id, owner, name)
        if repository.archived:
            raise RepositoryAccessError(
                f"{repository.full_name} is archived; it cannot be written to."
            )
        token = self._tokens.get(installation.id, repositories=[name])
        granted_contents = token.permissions.get("contents", "none")
        if granted_contents != "write":
            raise RepositoryAccessError(
                f"Installation token for {installation.id} has '{granted_contents}' access to "
                f"{repository.full_name} contents. Grant 'Contents: Read and write' on the App "
                "and re-approve the installation."
            )
        if self._audit is not None:
            self._audit.event(
                "repository.access.granted",
                repository=repository.full_name,
                installation_id=installation.id,
                default_branch=repository.default_branch,
            )
        return repository
