"""Exception hierarchy.

Every failure mode is explicit, so a workflow fails loudly instead of
silently degrading into an unsigned or unverified commit.
"""

from __future__ import annotations


class KirasyncError(Exception):
    """Base class for every error raised by this package."""


class ConfigurationError(KirasyncError):
    """Required configuration is missing or malformed."""


class AuthenticationError(KirasyncError):
    """The GitHub App could not authenticate."""


class InstallationNotFoundError(KirasyncError):
    """The App is not installed on the requested repository or account."""

    def __init__(self, owner: str, repository: str | None = None) -> None:
        target = f"{owner}/{repository}" if repository else owner
        super().__init__(
            f"The App is not installed on {target}. Install the App on that repository, "
            "or grant the installation access to all repositories, then retry."
        )
        self.owner = owner
        self.repository = repository


class InstallationSuspendedError(KirasyncError):
    """The installation exists but has been suspended."""

    def __init__(self, installation_id: int) -> None:
        super().__init__(
            f"Installation {installation_id} is suspended. Reactivate it in the App's "
            "installation settings before running automation."
        )
        self.installation_id = installation_id


class RepositoryAccessError(KirasyncError):
    """The installation cannot write to the repository."""


class EmptyCommitError(KirasyncError):
    """The requested changes would not change the tree, so no commit was created."""


class UnverifiedCommitError(KirasyncError):
    """GitHub did not confirm the commit as verified and attributed to the App bot.

    This is a fail-closed condition: the caller must not treat the commit as
    usable, and this package never falls back to an unsigned push.
    """

    def __init__(self, *, sha: str | None, reason: str, landed: bool, detail: str = "") -> None:
        state = "is on the branch" if landed else "was not pushed"
        message = (
            f"Commit {sha or '<none>'} {state} but GitHub does not report it as a verified "
            f"{'bot commit' if not detail else 'commit'} ({reason}). Refusing to continue."
        )
        if detail:
            message = f"{message} {detail}"
        super().__init__(message)
        self.sha = sha
        self.reason = reason
        self.landed = landed


class CommitConflictError(KirasyncError):
    """The branch moved while the commit was being built and could not be applied safely."""


class GitHubAPIError(KirasyncError):
    """A GitHub REST API call returned an unexpected status."""

    def __init__(
        self,
        *,
        method: str,
        path: str,
        status: int,
        message: str,
        request_id: str | None = None,
        documentation_url: str | None = None,
    ) -> None:
        target = path.split("?")[0]
        suffix = f" [request id {request_id}]" if request_id else ""
        super().__init__(f"{method} {target} failed with HTTP {status}: {message}{suffix}")
        self.method = method
        self.path = path
        self.status = status
        self.message = message
        self.request_id = request_id
        self.documentation_url = documentation_url
