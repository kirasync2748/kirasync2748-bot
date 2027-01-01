"""Reusable commit module producing GitHub-verified bot commits.

Why this module exists
----------------------
A commit pushed with ``git push`` using an installation token is **not**
signed and is not verified by GitHub. GitHub's documentation is explicit:

    Signature verification for bots will only work if the request is verified
    and authenticated as the GitHub App or bot and contains no custom author
    information, custom committer information, and no custom signature
    information, such as Commits API.

So the only supported path to a verified ``<app>[bot]`` commit is the Git
Database API (create tree -> create commit -> move ref), authenticated with an
installation token, with ``author``/``committer``/``signature`` omitted so that
GitHub fills in the bot identity and signs the commit itself.

This module implements exactly that path. It never sends author or committer
information, never sends a signature, never falls back to an unsigned push, and
verifies GitHub's ``verification.verified`` flag *before* moving the ref.
"""

from __future__ import annotations

import base64
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .audit import AuditLogger
from .auth import InstallationTokenProvider
from .client import GitHubClient
from .errors import (
    CommitConflictError,
    EmptyCommitError,
    GitHubAPIError,
    UnverifiedCommitError,
)
from .identity import BotIdentity
from .installations import InstallationManager
from .repositories import RepositoryAccess

VALID_FILE_MODES = frozenset({"100644", "100755", "120000"})
GITHUB_COMMITTER_NAME = "GitHub"
GITHUB_COMMITTER_EMAIL = "noreply@github.com"
_REPO_PART = re.compile(r"^[A-Za-z0-9_.-]+$")
_INVALID_BRANCH_CHARS = re.compile(r"[\x00-\x1f\x7f ~^:?*\[\\]")


def _is_github_signing_committer(git_identity: Mapping[str, Any] | None) -> bool:
    """True when a git committer block is GitHub's own signing identity.

    When GitHub signs a commit created through the Git Database API for a
    GitHub App, it sets ``author`` to ``<slug>[bot]`` and ``committer`` to
    ``GitHub <noreply@github.com>`` (user ``web-flow``).
    """
    if not git_identity:
        return False
    name = str(git_identity.get("name") or "").strip()
    email = str(git_identity.get("email") or "").strip().lower()
    return name == GITHUB_COMMITTER_NAME and email == GITHUB_COMMITTER_EMAIL


def parse_repository(full_name: str) -> tuple[str, str]:
    """Split ``owner/name`` and reject anything that is not a plain repo slug."""
    parts = (full_name or "").strip().split("/")
    if len(parts) != 2:
        raise ValueError(f"repository must be 'owner/name', got {full_name!r}")
    owner, name = parts
    for part in (owner, name):
        if not _REPO_PART.match(part) or part in {".", ".."}:
            raise ValueError(f"invalid repository component {part!r}")
    return owner, name


def _validate_branch_name(branch: str) -> str:
    """Validate a short git branch name (without ``refs/heads/``)."""
    name = branch.strip()
    if not name:
        raise ValueError("branch name must not be empty")
    if name.startswith(("refs/heads/", "/", "-")) or name.endswith(("/", ".", ".lock")):
        raise ValueError(f"invalid branch name {branch!r}")
    if ".." in name or "//" in name or "@{" in name or _INVALID_BRANCH_CHARS.search(name):
        raise ValueError(f"invalid branch name {branch!r}")
    return name


@dataclass(frozen=True, slots=True)
class FileChange:
    """One file to write or delete in the commit."""

    path: str
    content: str | None = None
    mode: str = "100644"
    binary: bool = False

    def __post_init__(self) -> None:
        if (
            not self.path
            or not self.path.strip()
            or "\x00" in self.path
            or "\\" in self.path
            or self.path.startswith("/")
            or self.path.endswith("/")
        ):
            raise ValueError(f"invalid repository path {self.path!r}")
        segments = self.path.split("/")
        if any(seg in {"", ".", "..", ".git"} for seg in segments):
            raise ValueError(f"invalid repository path {self.path!r}")
        if self.mode not in VALID_FILE_MODES:
            raise ValueError(f"unsupported file mode {self.mode!r}")

    @classmethod
    def write(cls, path: str, content: str, *, mode: str = "100644") -> FileChange:
        return cls(path=path, content=content, mode=mode)

    @classmethod
    def write_bytes(cls, path: str, data: bytes, *, mode: str = "100644") -> FileChange:
        """Write a binary file. The committer uploads it as a base64 blob."""
        return cls(
            path=path,
            content=base64.b64encode(data).decode("ascii"),
            mode=mode,
            binary=True,
        )

    @classmethod
    def from_path(cls, path: str, local_path: str | Path) -> FileChange:
        """Build a change from a local file: UTF-8 text stays inline, the rest becomes a blob."""
        data = Path(local_path).read_bytes()
        try:
            return cls.write(path, data.decode("utf-8"))
        except UnicodeDecodeError:
            return cls.write_bytes(path, data)

    @classmethod
    def delete(cls, path: str) -> FileChange:
        return cls(path=path, content=None)

    @property
    def is_delete(self) -> bool:
        return self.content is None

    def tree_entry(self) -> dict[str, Any]:
        if self.is_delete:
            return {"path": self.path, "mode": self.mode, "type": "blob", "sha": None}
        if self.binary:
            raise ValueError(f"{self.path!r} is binary; it needs a blob upload before the tree")
        return {
            "path": self.path,
            "mode": self.mode,
            "type": "blob",
            "content": self.content,
        }


@dataclass(frozen=True, slots=True)
class CommitResult:
    """Outcome of a successful, verified commit."""

    owner: str
    repository: str
    branch: str
    sha: str
    tree_sha: str
    verified: bool
    verification_reason: str
    author_login: str
    author_email: str
    created_branch: bool
    attempts: int

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repository}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "repository": self.full_name,
            "branch": self.branch,
            "sha": self.sha,
            "tree_sha": self.tree_sha,
            "verified": self.verified,
            "verification_reason": self.verification_reason,
            "author": self.author_login,
            "author_email": self.author_email,
            "created_branch": self.created_branch,
            "attempts": self.attempts,
        }


class _RetryCommit(Exception):
    """Internal signal: the branch moved, rebuild the commit on the new head."""


class VerifiedCommitter:
    """Create commits that GitHub signs and marks as verified."""

    def __init__(
        self,
        *,
        tokens: InstallationTokenProvider,
        installations: InstallationManager,
        repositories: RepositoryAccess,
        identity: BotIdentity,
        audit: AuditLogger | None = None,
        max_attempts: int = 3,
        confirm: bool = True,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._tokens = tokens
        self._installations = installations
        self._repositories = repositories
        self._identity = identity
        self._audit = audit
        self._max_attempts = max_attempts
        self._confirm = confirm
        self._sleep = sleep

    @property
    def identity(self) -> BotIdentity:
        return self._identity

    def commit(
        self,
        *,
        repository: str,
        branch: str,
        message: str,
        changes: Sequence[FileChange],
        base_branch: str | None = None,
        expected_head: str | None = None,
        installation_id: int | None = None,
    ) -> CommitResult:
        """Commit ``changes`` to ``branch`` and return the verified result.

        Raises ``UnverifiedCommitError`` when GitHub does not report the commit
        as verified and attributed to the App bot. Nothing is pushed in that case.
        """
        owner, name = parse_repository(repository)
        if not (message or "").strip():
            raise ValueError("commit message must not be empty")
        if not changes:
            raise ValueError("at least one file change is required")

        # Last change for a path wins, so a duplicate path cannot reach the tree API.
        deduped: dict[str, FileChange] = {change.path: change for change in changes}
        normalized_expected_head = (
            expected_head.strip().lower() if expected_head is not None else None
        )

        installation = (
            self._installations.get(installation_id)
            if installation_id is not None
            else self._installations.for_repository(owner, name)
        )
        self._installations.require_active(installation)
        repo = self._repositories.require_writable(installation, owner, name)
        canonical_owner = repo.owner or owner
        canonical_name = repo.name or name
        raw_target_branch = (branch or "").strip() or repo.default_branch
        target_branch = _validate_branch_name(raw_target_branch)
        raw_base_branch = (base_branch or "").strip() or repo.default_branch
        resolved_base_branch = _validate_branch_name(raw_base_branch)

        client = self._tokens.client(installation.id, repositories=[canonical_name])
        blob_cache: dict[str, str] = {}
        try:
            last_conflict: _RetryCommit | None = None
            for attempt in range(1, self._max_attempts + 1):
                try:
                    return self._attempt(
                        client,
                        owner=canonical_owner,
                        repository=canonical_name,
                        branch=target_branch,
                        base_branch=resolved_base_branch,
                        message=message.strip(),
                        changes=list(deduped.values()),
                        expected_head=normalized_expected_head,
                        installation_id=installation.id,
                        attempt=attempt,
                        blob_cache=blob_cache,
                    )
                except _RetryCommit as exc:
                    last_conflict = exc
                    if self._audit is not None:
                        self._audit.event(
                            "commit.retry",
                            level="warning",
                            repository=f"{canonical_owner}/{canonical_name}",
                            branch=target_branch,
                            attempt=attempt,
                            reason=str(exc),
                        )
                    if attempt < self._max_attempts:
                        self._sleep(0.5 * attempt)
            raise CommitConflictError(
                f"Could not commit to {canonical_owner}/{canonical_name}:{target_branch} after "
                f"{self._max_attempts} attempts ({last_conflict})."
            ) from last_conflict
        finally:
            client.close()

    def verify_commit(
        self,
        *,
        repository: str,
        sha: str,
        installation_id: int | None = None,
    ) -> dict[str, Any]:
        """Re-read a commit and report GitHub's verification verdict."""
        owner, name = parse_repository(repository)
        commit_sha = (sha or "").strip()
        if not commit_sha:
            raise ValueError("commit sha must not be empty")
        installation = (
            self._installations.get(installation_id)
            if installation_id is not None
            else self._installations.for_repository(owner, name)
        )
        client = self._tokens.client(installation.id, repositories=[name])
        repo_path = f"/repos/{quote(owner, safe='')}/{quote(name, safe='')}"
        try:
            payload = client.get(f"{repo_path}/commits/{quote(commit_sha, safe='')}")
        finally:
            client.close()
        commit_info = payload.get("commit") or {}
        verification = commit_info.get("verification") or {}
        git_author = commit_info.get("author") or {}
        return {
            "repository": f"{owner}/{name}",
            "sha": payload.get("sha", commit_sha),
            "verified": verification.get("verified") is True,
            "verification_reason": str(verification.get("reason") or ""),
            "signature_type": str(verification.get("signature_type") or ""),
            "author": str(git_author.get("name") or ""),
            "author_email": str(git_author.get("email") or ""),
            "attributed_to": str((payload.get("author") or {}).get("login") or ""),
            "matches_bot": self._identity.matches(git_author),
        }

    # -- internals ---------------------------------------------------------

    def _attempt(
        self,
        client: GitHubClient,
        *,
        owner: str,
        repository: str,
        branch: str,
        base_branch: str,
        message: str,
        changes: Sequence[FileChange],
        expected_head: str | None,
        installation_id: int,
        attempt: int,
        blob_cache: dict[str, str],
    ) -> CommitResult:
        repo_path = f"/repos/{quote(owner, safe='')}/{quote(repository, safe='')}"
        # Resolve head and check expected_head before uploading blobs so a
        # rejected commit writes nothing to the repository.
        head_sha, created_branch = self._resolve_head(
            client,
            repo_path,
            branch=branch,
            base_branch=base_branch,
            owner=owner,
            repository=repository,
        )

        if expected_head is not None and head_sha.lower() != expected_head:
            raise CommitConflictError(
                f"{owner}/{repository}:{branch} is at {head_sha}, expected {expected_head}; "
                "nothing was written."
            )

        entries = [self._tree_entry(client, repo_path, change, blob_cache) for change in changes]

        base_commit = client.get(f"{repo_path}/git/commits/{quote(head_sha, safe='')}")
        base_tree = str(base_commit["tree"]["sha"])

        tree = client.post(
            f"{repo_path}/git/trees",
            json_body={"base_tree": base_tree, "tree": entries},
        )
        new_tree = str(tree["sha"])
        if new_tree == base_tree:
            raise EmptyCommitError(
                f"{owner}/{repository}:{branch} already has this exact content; "
                "no commit was created (empty commits are not allowed)."
            )

        # No author, no committer, no signature: that is what makes GitHub
        # attribute the commit to the App bot and sign it.
        commit = client.post(
            f"{repo_path}/git/commits",
            json_body={"message": message, "tree": new_tree, "parents": [head_sha]},
        )
        sha = str(commit["sha"])

        # Fail closed before the ref moves.
        self._assert_verified(commit, sha=sha, landed=False)

        try:
            self._move_ref(client, repo_path, branch=branch, sha=sha, create=created_branch)
        except GitHubAPIError as exc:
            if exc.status in {409, 422}:
                raise _RetryCommit(f"ref update rejected: {exc.message}") from exc
            raise

        verification = commit.get("verification") or {}
        if self._confirm:
            self._confirm_on_remote(client, owner=owner, repository=repository, sha=sha)

        author = commit.get("author") or {}
        result = CommitResult(
            owner=owner,
            repository=repository,
            branch=branch,
            sha=sha,
            tree_sha=new_tree,
            verified=verification.get("verified") is True,
            verification_reason=str(verification.get("reason") or ""),
            author_login=str(author.get("name") or ""),
            author_email=str(author.get("email") or ""),
            created_branch=created_branch,
            attempts=attempt,
        )
        if self._audit is not None:
            self._audit.event(
                "commit.created",
                repository=f"{owner}/{repository}",
                branch=branch,
                sha=sha,
                tree=new_tree,
                parent=head_sha,
                verified=result.verified,
                author=result.author_login,
                created_branch=created_branch,
                installation_id=installation_id,
                attempt=attempt,
            )
        return result

    @staticmethod
    def _tree_entry(
        client: GitHubClient,
        repo_path: str,
        change: FileChange,
        blob_cache: dict[str, str],
    ) -> dict[str, Any]:
        """Text goes inline in the tree; binary content is uploaded as a base64 blob first."""
        if not change.binary:
            return change.tree_entry()
        content = change.content or ""
        blob_sha = blob_cache.get(content)
        if blob_sha is None:
            blob = client.post(
                f"{repo_path}/git/blobs",
                json_body={"content": content, "encoding": "base64"},
            )
            blob_sha = str(blob["sha"])
            blob_cache[content] = blob_sha
        return {
            "path": change.path,
            "mode": change.mode,
            "type": "blob",
            "sha": blob_sha,
        }

    def _resolve_head(
        self,
        client: GitHubClient,
        repo_path: str,
        *,
        branch: str,
        base_branch: str,
        owner: str,
        repository: str,
    ) -> tuple[str, bool]:
        """Return (head sha, needs_branch_creation)."""
        ref_path = f"{repo_path}/git/ref/heads/{quote(branch, safe='/')}"
        try:
            ref = client.get(ref_path)
            return str(ref["object"]["sha"]), False
        except GitHubAPIError as exc:
            if exc.status == 409:
                raise CommitConflictError(
                    f"{owner}/{repository} is empty; create an initial commit before using the bot."
                ) from exc
            if exc.status != 404:
                raise

        base_path = f"{repo_path}/git/ref/heads/{quote(base_branch, safe='/')}"
        try:
            base_ref = client.get(base_path)
        except GitHubAPIError as exc:
            if exc.status == 409:
                raise CommitConflictError(
                    f"{owner}/{repository} is empty; create an initial commit before using the bot."
                ) from exc
            if exc.status == 404:
                raise CommitConflictError(
                    f"{owner}/{repository} has no branch {base_branch!r} to branch from."
                ) from exc
            raise
        return str(base_ref["object"]["sha"]), True

    def _move_ref(
        self,
        client: GitHubClient,
        repo_path: str,
        *,
        branch: str,
        sha: str,
        create: bool,
    ) -> None:
        if create:
            client.post(
                f"{repo_path}/git/refs",
                json_body={"ref": f"refs/heads/{branch}", "sha": sha},
            )
        else:
            client.patch(
                f"{repo_path}/git/refs/heads/{quote(branch, safe='/')}",
                json_body={"sha": sha, "force": False},
            )

    def _matches_role(self, role: str, git_identity: Mapping[str, Any] | None) -> bool:
        if self._identity.matches(git_identity):
            return True
        return role == "committer" and _is_github_signing_committer(git_identity)

    def _assert_verified(
        self, commit_payload: Mapping[str, Any], *, sha: str, landed: bool
    ) -> None:
        verification = commit_payload.get("verification") or {}
        if verification.get("verified") is not True:
            raise UnverifiedCommitError(
                sha=sha,
                reason=str(verification.get("reason") or "GitHub returned no verification record"),
                landed=landed,
            )
        for role in ("author", "committer"):
            if not self._matches_role(role, commit_payload.get(role)):
                raise UnverifiedCommitError(
                    sha=sha,
                    reason=(
                        f"{role} is {commit_payload.get(role)!r}, expected {self._identity.login}"
                    ),
                    landed=landed,
                )

    def _confirm_on_remote(
        self, client: GitHubClient, *, owner: str, repository: str, sha: str
    ) -> None:
        repo_path = f"/repos/{quote(owner, safe='')}/{quote(repository, safe='')}"
        payload: Mapping[str, Any] | None = None
        for attempt in range(3):
            try:
                payload = client.get(f"{repo_path}/commits/{quote(sha, safe='')}")
                break
            except GitHubAPIError as exc:
                if exc.status == 404 and attempt < 2:
                    self._sleep(0.5 * (attempt + 1))
                    continue
                raise

        commit_info = (payload or {}).get("commit") or {}
        verification = commit_info.get("verification") or {}
        if verification.get("verified") is not True:
            raise UnverifiedCommitError(
                sha=sha,
                reason=str(verification.get("reason") or "GitHub returned no verification record"),
                landed=True,
                detail="The commit is on the branch; delete or revert it before retrying.",
            )

        login = str(((payload or {}).get("author") or {}).get("login") or "")
        if login and login != self._identity.login:
            raise UnverifiedCommitError(
                sha=sha,
                reason=f"GitHub attributes the commit to {login}",
                landed=True,
            )
        for role in ("author", "committer"):
            identity_block = commit_info.get(role)
            if identity_block and not self._matches_role(role, identity_block):
                raise UnverifiedCommitError(
                    sha=sha,
                    reason=f"remote {role} is {identity_block!r}, expected {self._identity.login}",
                    landed=True,
                    detail="The commit is on the branch; delete or revert it before retrying.",
                )
        if self._audit is not None:
            self._audit.event(
                "commit.verified",
                repository=f"{owner}/{repository}",
                sha=sha,
                verification_reason=str(verification.get("reason") or ""),
                attributed_to=login,
            )
