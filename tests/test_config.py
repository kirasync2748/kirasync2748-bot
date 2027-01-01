"""Configuration loading and credential hygiene."""

from __future__ import annotations

import pytest

from kirasync_bot import AppCredentials, Settings
from kirasync_bot.config import normalize_private_key
from kirasync_bot.errors import ConfigurationError


def test_from_env_reads_the_expected_variables(rsa_private_key_pem):
    settings = Settings.from_env(
        {
            "KIRASYNC_APP_ID": "123456",
            "KIRASYNC_PRIVATE_KEY": rsa_private_key_pem,
        }
    )

    assert settings.credentials.app_id == 123456
    assert settings.credentials.private_key.startswith("-----BEGIN PRIVATE KEY-----")
    assert settings.api_url == "https://api.github.com"


def test_escaped_newlines_are_restored(rsa_private_key_pem):
    escaped = rsa_private_key_pem.replace("\n", "\\n")

    settings = Settings.from_env({"KIRASYNC_APP_ID": "1", "KIRASYNC_PRIVATE_KEY": escaped})

    assert "\n" in settings.credentials.private_key
    assert "\\n" not in settings.credentials.private_key


def test_private_key_can_come_from_a_file(tmp_path, rsa_private_key_pem):
    key_file = tmp_path / "app.pem"
    key_file.write_text(rsa_private_key_pem, encoding="utf-8")

    settings = Settings.from_env(
        {"KIRASYNC_APP_ID": "1", "KIRASYNC_PRIVATE_KEY_FILE": str(key_file)}
    )

    assert "PRIVATE KEY" in settings.credentials.private_key


def test_missing_app_id_is_a_configuration_error():
    with pytest.raises(ConfigurationError, match="KIRASYNC_APP_ID"):
        Settings.from_env({"KIRASYNC_PRIVATE_KEY": "-----BEGIN PRIVATE KEY-----\nx\n"})


def test_non_numeric_app_id_is_a_configuration_error():
    with pytest.raises(ConfigurationError, match="numeric"):
        Settings.from_env(
            {
                "KIRASYNC_APP_ID": "Iv1.abc",
                "KIRASYNC_PRIVATE_KEY": "-----BEGIN PRIVATE KEY-----\nx\n",
            }
        )


def test_missing_private_key_is_a_configuration_error():
    with pytest.raises(ConfigurationError, match="KIRASYNC_PRIVATE_KEY"):
        Settings.from_env({"KIRASYNC_APP_ID": "1"})


def test_non_pem_private_key_is_a_configuration_error():
    with pytest.raises(ConfigurationError, match="PEM"):
        Settings.from_env({"KIRASYNC_APP_ID": "1", "KIRASYNC_PRIVATE_KEY": "not-a-key"})


def test_api_url_can_be_overridden():
    settings = Settings.from_env(
        {
            "KIRASYNC_APP_ID": "1",
            "KIRASYNC_PRIVATE_KEY": "-----BEGIN PRIVATE KEY-----\nx\n",
            "GITHUB_API_URL": "https://ghe.example.com/api/v3",
        }
    )

    assert settings.api_url == "https://ghe.example.com/api/v3"


def test_credentials_repr_never_contains_the_key(rsa_private_key_pem):
    credentials = AppCredentials(app_id=1, private_key=rsa_private_key_pem)

    assert "PRIVATE KEY" not in repr(credentials)
    assert "PRIVATE KEY" not in str(credentials)
    assert "app_id=1" in repr(credentials)


def test_invalid_app_id_is_rejected_at_construction(rsa_private_key_pem):
    with pytest.raises(ConfigurationError):
        AppCredentials(app_id=0, private_key=rsa_private_key_pem)


def test_normalize_private_key_adds_a_trailing_newline(rsa_private_key_pem):
    normalized = normalize_private_key(rsa_private_key_pem.strip())

    assert normalized.endswith("\n")


def test_normalize_private_key_strips_quotes_and_crlf(rsa_private_key_pem):
    wrapped = '"' + rsa_private_key_pem.strip().replace("\n", "\\r\\n") + '"'

    normalized = normalize_private_key(wrapped)

    assert "\\r" not in normalized
    assert "\r" not in normalized
    assert normalized.startswith("-----BEGIN PRIVATE KEY-----\n")
    assert normalized.endswith("\n")


def test_bool_app_id_is_rejected(rsa_private_key_pem):
    with pytest.raises(ConfigurationError):
        AppCredentials(app_id=True, private_key=rsa_private_key_pem)


def test_unicode_digits_app_id_is_rejected():
    with pytest.raises(ConfigurationError, match="numeric"):
        Settings.from_env(
            {
                "KIRASYNC_APP_ID": "١٢٣",
                "KIRASYNC_PRIVATE_KEY": "-----BEGIN PRIVATE KEY-----\nx\n",
            }
        )


def test_whitespace_private_key_falls_back_to_file(tmp_path, rsa_private_key_pem):
    key_file = tmp_path / "app.pem"
    key_file.write_text(rsa_private_key_pem, encoding="utf-8")

    settings = Settings.from_env(
        {
            "KIRASYNC_APP_ID": "1",
            "KIRASYNC_PRIVATE_KEY": "   ",
            "KIRASYNC_PRIVATE_KEY_FILE": str(key_file),
        }
    )

    assert "PRIVATE KEY" in settings.credentials.private_key


def test_invalid_api_url_is_a_configuration_error(rsa_private_key_pem):
    with pytest.raises(ConfigurationError, match="GITHUB_API_URL"):
        Settings.from_env(
            {
                "KIRASYNC_APP_ID": "1",
                "KIRASYNC_PRIVATE_KEY": rsa_private_key_pem,
                "GITHUB_API_URL": "not-a-url",
            }
        )


def test_missing_key_file_is_a_configuration_error(tmp_path):
    with pytest.raises(ConfigurationError, match="Could not read"):
        Settings.from_env(
            {
                "KIRASYNC_APP_ID": "1",
                "KIRASYNC_PRIVATE_KEY_FILE": str(tmp_path / "missing.pem"),
            }
        )
