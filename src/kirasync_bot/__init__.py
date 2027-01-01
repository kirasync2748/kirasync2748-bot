"""kirasync2748 GitHub App toolkit.

Public entry points:

* :class:`kirasync_bot.GitHubApp` - one facade for every repository task
* :class:`kirasync_bot.AppAuthenticator` - JWT and installation tokens
* :class:`kirasync_bot.VerifiedCommitter` - GitHub-verified bot commits
"""

from .app import GitHubApp
from .audit import AuditLogger
from .auth import AppAuthenticator, InstallationToken, InstallationTokenProvider, build_jwt
from .commits import CommitResult, FileChange, VerifiedCommitter, parse_repository
from .config import AppCredentials, Settings
from .errors import (
    AuthenticationError,
    CommitConflictError,
    ConfigurationError,
    EmptyCommitError,
    GitHubAPIError,
    InstallationNotFoundError,
    InstallationSuspendedError,
    KirasyncError,
    RepositoryAccessError,
    UnverifiedCommitError,
)
from .identity import BotIdentity, resolve_bot_identity
from .installations import Installation, InstallationManager
from .repositories import Repository, RepositoryAccess

__version__ = "1.0.0"

__all__ = [
    "AppAuthenticator",
    "AppCredentials",
    "AuditLogger",
    "AuthenticationError",
    "BotIdentity",
    "CommitConflictError",
    "CommitResult",
    "ConfigurationError",
    "EmptyCommitError",
    "FileChange",
    "GitHubAPIError",
    "GitHubApp",
    "Installation",
    "InstallationManager",
    "InstallationNotFoundError",
    "InstallationSuspendedError",
    "InstallationToken",
    "InstallationTokenProvider",
    "KirasyncError",
    "Repository",
    "RepositoryAccess",
    "RepositoryAccessError",
    "Settings",
    "UnverifiedCommitError",
    "VerifiedCommitter",
    "__version__",
    "build_jwt",
    "parse_repository",
    "resolve_bot_identity",
]
