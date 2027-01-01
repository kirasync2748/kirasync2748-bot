"""Facade wiring authentication, installations, repository access and commits."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from .audit import AuditLogger
from .auth import AppAuthenticator, InstallationTokenProvider
from .client import GitHubClient
from .commits import CommitResult, FileChange, VerifiedCommitter
from .config import REQUIRED_REPOSITORY_PERMISSIONS, Settings
from .identity import BotIdentity, resolve_bot_identity
from .installations import InstallationManager
from .repositories import RepositoryAccess


class GitHubApp:
    """One reusable App instance for every repository automation task."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: Any | None = None,
        identity_token: str | None = None,
        audit: AuditLogger | None = None,
        clock: Callable[[], float] = time.time,
        confirm_commits: bool = True,
        max_commit_attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_commit_attempts < 1:
            raise ValueError("max_commit_attempts must be at least 1")
        self.settings = settings
        self.audit = audit if audit is not None else AuditLogger(app_id=settings.credentials.app_id)
        self._clock = clock
        self._sleep = sleep
        self._confirm_commits = confirm_commits
        self._max_commit_attempts = max_commit_attempts
        self._transport = transport
        self._identity_token = identity_token

        self.authenticator = AppAuthenticator(
            settings.credentials,
            base_url=settings.api_url,
            transport=transport,
            clock=clock,
            audit=self.audit,
        )
        self.tokens = InstallationTokenProvider(self.authenticator, clock=clock, audit=self.audit)
        self.installations = InstallationManager(self.authenticator, audit=self.audit)
        self.repositories = RepositoryAccess(tokens=self.tokens, audit=self.audit)
        self._identity: BotIdentity | None = None
        self._committer: VerifiedCommitter | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, **kwargs: Any) -> GitHubApp:
        values = os.environ if env is None else env
        identity_token = (values.get("KIRASYNC_IDENTITY_TOKEN") or "").strip() or None
        kwargs.setdefault("identity_token", identity_token)
        return cls(Settings.from_env(values), **kwargs)

    # -- identity ----------------------------------------------------------

    def identity(self, *, refresh: bool = False) -> BotIdentity:
        if self._identity is None or refresh:
            with GitHubClient(
                base_url=self.settings.api_url,
                token=self._identity_token,
                transport=self._transport,
            ) as user_client:
                self._identity = resolve_bot_identity(
                    self.authenticator.client,
                    app_slug=self.settings.credentials.app_slug,
                    user_client=user_client,
                )
            self._committer = None
        return self._identity

    @property
    def committer(self) -> VerifiedCommitter:
        if self._committer is None:
            self._committer = VerifiedCommitter(
                tokens=self.tokens,
                installations=self.installations,
                repositories=self.repositories,
                identity=self.identity(),
                audit=self.audit,
                max_attempts=self._max_commit_attempts,
                confirm=self._confirm_commits,
                sleep=self._sleep,
            )
        return self._committer

    # -- convenience -------------------------------------------------------

    def commit(
        self,
        *,
        repository: str,
        branch: str,
        message: str,
        changes: Sequence[FileChange],
        **kwargs: Any,
    ) -> CommitResult:
        return self.committer.commit(
            repository=repository, branch=branch, message=message, changes=changes, **kwargs
        )

    def doctor(self) -> dict[str, Any]:
        """Self-check: who am I, and where am I installed?"""
        app = self.authenticator.app()
        identity = self.identity()
        installations = self.installations.list()
        actual_slug = str(app.get("slug") or "")

        warnings: list[str] = []
        configured_slug = self.settings.credentials.app_slug
        if configured_slug and actual_slug and configured_slug != actual_slug:
            warnings.append(
                f"KIRASYNC_APP_SLUG is {configured_slug!r}, but GitHub reports {actual_slug!r}."
            )
        if not installations:
            warnings.append(
                "The App is not installed on any account or repository yet. "
                "Install it from the App's settings page before running automation."
            )
        for installation in installations:
            if installation.suspended:
                warnings.append(f"Installation {installation.id} is suspended.")
            if not installation.has_permission("contents", "write"):
                warnings.append(
                    f"Installation {installation.id} ({installation.account_login}) lacks "
                    "'Contents: Read and write'."
                )

        return {
            "app": {
                "id": int(app["id"]),
                "slug": actual_slug,
                "name": str(app.get("name") or ""),
                "owner": str((app.get("owner") or {}).get("login") or ""),
                "html_url": str(app.get("html_url") or ""),
            },
            "bot": identity.as_dict(),
            "required_repository_permissions": dict(REQUIRED_REPOSITORY_PERMISSIONS),
            "installations": [installation.as_dict() for installation in installations],
            "warnings": warnings,
        }

    def close(self) -> None:
        self.authenticator.close()

    def __enter__(self) -> GitHubApp:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
