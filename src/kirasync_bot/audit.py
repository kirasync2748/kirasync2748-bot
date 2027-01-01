"""Structured audit logging that cannot leak credentials.

Every record is a single JSON line so workflow logs stay machine-readable.
Values are scrubbed for tokens, private keys and JWTs before they are written;
tests assert that a logged secret never reaches the stream.
"""

from __future__ import annotations

import json
import re
import sys
import threading
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, TextIO

REDACTED = "[REDACTED]"

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Installation tokens, user-to-server tokens, PATs, refresh tokens.
    re.compile(r"gh[pousr]_[A-Za-z0-9_]{16,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    # Any PEM private key block.
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    # Compact JWS / JWT.
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
)

_SENSITIVE_KEYS = frozenset(
    {
        "token",
        "private_key",
        "private-key",
        "authorization",
        "x-authorization",
        "jwt",
        "secret",
        "client_secret",
        "password",
        "access_token",
        "access-token",
        "api_key",
        "cookie",
    }
)


def scrub_text(value: str) -> str:
    """Replace anything that looks like a credential."""
    scrubbed = value
    for pattern in _SECRET_PATTERNS:
        scrubbed = pattern.sub(REDACTED, scrubbed)
    return scrubbed


def redact(value: Any) -> Any:
    """Recursively scrub a value before it is logged."""
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, Mapping):
        return {
            str(key): REDACTED if str(key).lower() in _SENSITIVE_KEYS else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [redact(item) for item in value]
    return value


class AuditLogger:
    """Append-only JSON audit trail on a stream (stderr by default)."""

    def __init__(
        self,
        *,
        stream: TextIO | None = None,
        app_id: int | None = None,
        enabled: bool = True,
    ) -> None:
        self._stream = stream if stream is not None else sys.stderr
        self._app_id = app_id
        self._enabled = enabled
        self._lock = threading.Lock()
        self.records: list[dict[str, Any]] = []

    def event(self, action: str, *, level: str = "info", **fields: Any) -> dict[str, Any]:
        record: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(timespec="seconds"),
            "level": level,
            "action": action,
        }
        if self._app_id is not None:
            record["app_id"] = self._app_id
        record.update({key: redact(value) for key, value in fields.items()})
        line = json.dumps(record, sort_keys=True) + "\n"
        with self._lock:
            self.records.append(record)
            if self._enabled:
                self._stream.write(line)
                self._stream.flush()
        return record

    def error(self, action: str, exc: BaseException, **fields: Any) -> dict[str, Any]:
        """Log a failure by type and message, never by traceback contents."""
        return self.event(
            action,
            level="error",
            error_type=type(exc).__name__,
            error=scrub_text(str(exc)),
            **fields,
        )
