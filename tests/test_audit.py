"""Audit logging must be useful and must never leak credentials."""

from __future__ import annotations

import io
import json

import pytest

from kirasync_bot.audit import REDACTED, AuditLogger, redact, scrub_text

FAKE_INSTALLATION_TOKEN = "ghs_" + "a1b2c3d4e5f6g7h8i9j0"
FAKE_JWT = (
    "eyJhbGciOiJSUzI1NiJ9"
    ".eyJpYXQiOjE3MDAwMDAwMDAsImV4cCI6MTcwMDAwMDYwMCwiaXNzIjoiMTIzIn0"
    ".c2lnbmF0dXJlLXZhbHVl"
)
FAKE_PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIEogIBAAKCAQEA\n-----END RSA PRIVATE KEY-----"


def test_scrub_text_removes_tokens_jwts_and_keys():
    text = f"{FAKE_INSTALLATION_TOKEN} {FAKE_JWT} {FAKE_PEM}"

    scrubbed = scrub_text(text)

    assert FAKE_INSTALLATION_TOKEN not in scrubbed
    assert FAKE_JWT not in scrubbed
    assert "MIIEogIBAAKCAQEA" not in scrubbed
    assert REDACTED in scrubbed


def test_redact_hides_sensitive_keys():
    redacted = redact({"token": FAKE_INSTALLATION_TOKEN, "repository": "kirasync2748/demo"})

    assert redacted == {"token": REDACTED, "repository": "kirasync2748/demo"}


def test_redact_walks_nested_structures():
    redacted = redact({"items": [{"private_key": FAKE_PEM}]})

    assert redacted["items"][0]["private_key"] == REDACTED


def test_logger_writes_one_json_line_per_event():
    stream = io.StringIO()
    logger = AuditLogger(stream=stream, app_id=123456)

    logger.event("commit.created", repository="kirasync2748/demo", verified=True)

    lines = stream.getvalue().strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["action"] == "commit.created"
    assert record["app_id"] == 123456
    assert record["verified"] is True


def test_logger_never_writes_a_secret():
    stream = io.StringIO()
    logger = AuditLogger(stream=stream)

    logger.event(
        "auth.token.issued",
        token=FAKE_INSTALLATION_TOKEN,
        note=f"used {FAKE_INSTALLATION_TOKEN}",
        jwt=FAKE_JWT,
    )

    output = stream.getvalue()
    assert FAKE_INSTALLATION_TOKEN not in output
    assert FAKE_JWT not in output
    assert output.count(REDACTED) >= 3


def test_error_records_carry_the_type_not_the_traceback():
    stream = io.StringIO()
    logger = AuditLogger(stream=stream)

    logger.error("commit.failed", RuntimeError(f"boom {FAKE_INSTALLATION_TOKEN}"))

    record = json.loads(stream.getvalue().strip())
    assert record["level"] == "error"
    assert record["error_type"] == "RuntimeError"
    assert FAKE_INSTALLATION_TOKEN not in record["error"]


def test_disabled_logger_keeps_records_but_writes_nothing():
    stream = io.StringIO()
    logger = AuditLogger(stream=stream, enabled=False)

    logger.event("commit.created")

    assert stream.getvalue() == ""
    assert len(logger.records) == 1


@pytest.mark.parametrize(
    "field", ["token", "private_key", "private-key", "authorization", "api_key", "client_secret"]
)
def test_sensitive_field_names_are_always_redacted(field):
    assert redact({field: "value"})[field] == REDACTED


def test_concurrent_logging_writes_valid_json_lines():
    import threading

    stream = io.StringIO()
    logger = AuditLogger(stream=stream)

    def write_batch(worker_id: int) -> None:
        for i in range(25):
            logger.event("worker.tick", worker=worker_id, index=i)

    threads = [threading.Thread(target=write_batch, args=(idx,)) for idx in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    lines = stream.getvalue().strip().splitlines()
    assert len(lines) == 100
    assert len(logger.records) == 100
    assert all(json.loads(line)["action"] == "worker.tick" for line in lines)
