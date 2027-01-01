"""Configuration and credential loading.

Credentials are read from the environment only. They are never written to
disk, never echoed, and never included in log records.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .client import DEFAULT_API_URL
from .errors import ConfigurationError

APP_ID_ENV = "KIRASYNC_APP_ID"
PRIVATE_KEY_ENV = "KIRASYNC_PRIVATE_KEY"
PRIVATE_KEY_FILE_ENV = "KIRASYNC_PRIVATE_KEY_FILE"
APP_SLUG_ENV = "KIRASYNC_APP_SLUG"
API_URL_ENV = "GITHUB_API_URL"

# Least-privilege permissions the App needs for the automation in this repo.
# ``metadata`` is mandatory for every GitHub App; ``contents`` write is what
# allows the Git Database API to create commits and move refs.
REQUIRED_REPOSITORY_PERMISSIONS: Mapping[str, str] = {"contents": "write", "metadata": "read"}


def normalize_private_key(raw: str) -> str:
    """Return a usable PEM block from an env value that may contain ``\\n`` escapes."""
    key = raw.strip()
    if len(key) >= 2 and key[0] == key[-1] and key[0] in {'"', "'"}:
        key = key[1:-1].strip()
    if "\\n" in key and "-----BEGIN" in key:
        key = key.replace("\\r\\n", "\n").replace("\\n", "\n")
    key = key.replace("\r\n", "\n").replace("\r", "\n")
    if "BEGIN" not in key or "PRIVATE KEY-----" not in key:
        raise ConfigurationError(
            f"{PRIVATE_KEY_ENV} does not contain a PEM-encoded private key. "
            "Paste the full .pem file contents, including the BEGIN/END lines."
        )
    return key if key.endswith("\n") else f"{key}\n"


def _validate_api_url(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ConfigurationError(f"{API_URL_ENV} must be a valid http(s) URL, got {url!r}.")
    return url


@dataclass(frozen=True, slots=True)
class AppCredentials:
    """GitHub App identity: numeric App ID plus its PEM private key."""

    app_id: int
    private_key: str = field(repr=False)
    app_slug: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.app_id, bool) or not isinstance(self.app_id, int) or self.app_id <= 0:
            raise ConfigurationError(f"{APP_ID_ENV} must be the numeric GitHub App ID.")
        object.__setattr__(self, "private_key", normalize_private_key(self.private_key))

    @property
    def issuer(self) -> str:
        """JWT ``iss`` claim. The App ID is accepted by GitHub."""
        return str(self.app_id)

    def __repr__(self) -> str:
        return f"AppCredentials(app_id={self.app_id}, app_slug={self.app_slug!r}, private_key=***)"


@dataclass(frozen=True, slots=True)
class Settings:
    """Everything needed to talk to GitHub as the App."""

    credentials: AppCredentials
    api_url: str = DEFAULT_API_URL

    def __post_init__(self) -> None:
        object.__setattr__(self, "api_url", _validate_api_url(self.api_url.strip()))

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        values = os.environ if env is None else env
        raw_app_id = (values.get(APP_ID_ENV) or "").strip()
        if not raw_app_id:
            raise ConfigurationError(f"{APP_ID_ENV} is not set.")
        if not (raw_app_id.isascii() and raw_app_id.isdigit()):
            raise ConfigurationError(
                f"{APP_ID_ENV} must be numeric (the App ID, not the client ID)."
            )

        raw_key = (values.get(PRIVATE_KEY_ENV) or "").strip()
        if not raw_key:
            key_file = (values.get(PRIVATE_KEY_FILE_ENV) or "").strip()
            if not key_file:
                raise ConfigurationError(
                    f"{PRIVATE_KEY_ENV} is not set (or set {PRIVATE_KEY_FILE_ENV} to a path)."
                )
            try:
                raw_key = Path(key_file).expanduser().read_text(encoding="utf-8")
            except OSError as exc:
                raise ConfigurationError(f"Could not read {PRIVATE_KEY_FILE_ENV}: {exc}") from exc

        api_url = (values.get(API_URL_ENV) or DEFAULT_API_URL).strip() or DEFAULT_API_URL
        return cls(
            credentials=AppCredentials(
                app_id=int(raw_app_id),
                private_key=raw_key,
                app_slug=(values.get(APP_SLUG_ENV) or "").strip() or None,
            ),
            api_url=api_url,
        )
