"""CLI exit codes and output shape."""

from __future__ import annotations

import json
import runpy
import sys

import pytest

from kirasync_bot import cli


@pytest.fixture
def cli_app(monkeypatch, app_factory):
    """Point the CLI at the fake GitHub instead of real credentials."""

    def factory(**kwargs):
        return app_factory()

    monkeypatch.setattr(cli.GitHubApp, "from_env", staticmethod(factory))


def test_doctor_reports_app_and_bot_identity(cli_app, capsys):
    assert cli.main(["doctor"]) == cli.EXIT_OK

    payload = json.loads(capsys.readouterr().out)
    assert payload["app"]["id"] == 123456
    assert payload["app"]["owner"] == "kirasync2748"
    assert payload["bot"]["login"] == "kirasync2748[bot]"
    assert payload["bot"]["email"].endswith("+kirasync2748[bot]@users.noreply.github.com")
    assert payload["warnings"] == []


def test_installations_command_lists_installations(cli_app, capsys):
    assert cli.main(["installations"]) == cli.EXIT_OK

    payload = json.loads(capsys.readouterr().out)
    assert payload["installations"][0]["id"] == 42


def test_repos_command_lists_repositories(cli_app, capsys):
    assert cli.main(["repos", "--installation-id", "42"]) == cli.EXIT_OK

    payload = json.loads(capsys.readouterr().out)
    assert payload["repositories"][0]["full_name"] == "kirasync2748/demo"


def test_commit_command_reports_the_verified_sha(cli_app, capsys):
    exit_code = cli.main(
        [
            "commit",
            "--repo",
            "kirasync2748/demo",
            "--branch",
            "main",
            "--message",
            "chore: cli commit",
            "--set",
            "cli.txt=hello",
        ]
    )

    payload = json.loads(capsys.readouterr().out)
    assert exit_code == cli.EXIT_OK
    assert payload["verified"] is True
    assert payload["author"] == "kirasync2748[bot]"


def test_unverified_commit_exits_with_code_3(cli_app, fake, capsys):
    fake.sign_commits = False

    exit_code = cli.main(
        [
            "commit",
            "--repo",
            "kirasync2748/demo",
            "--branch",
            "main",
            "--message",
            "chore: cli commit",
            "--set",
            "cli.txt=hello",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_UNVERIFIED
    assert "unverified commit" in captured.err
    assert captured.out == ""


def test_verify_command_exits_with_code_3_for_unsigned_commits(cli_app, fake, capsys):
    head = fake.refs[("kirasync2748/demo", "heads/main")]

    exit_code = cli.main(["verify", "--repo", "kirasync2748/demo", "--sha", head])

    assert exit_code == cli.EXIT_UNVERIFIED
    assert "unverified commit" in capsys.readouterr().err


def test_missing_configuration_exits_with_code_2(monkeypatch, capsys):
    monkeypatch.delenv("KIRASYNC_APP_ID", raising=False)
    monkeypatch.delenv("KIRASYNC_PRIVATE_KEY", raising=False)
    monkeypatch.delenv("KIRASYNC_PRIVATE_KEY_FILE", raising=False)

    assert cli.main(["doctor"]) == cli.EXIT_CONFIG
    assert "configuration error" in capsys.readouterr().err


def test_version_flag_prints_the_package_version(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])

    assert exc.value.code == 0
    assert capsys.readouterr().out.strip().startswith("kirasync-bot ")


def test_commit_command_supports_set_file_and_delete(cli_app, tmp_path, capsys):
    local = tmp_path / "note.txt"
    local.write_text("hello", encoding="utf-8")

    exit_code = cli.main(
        [
            "commit",
            "--repo",
            "kirasync2748/demo",
            "--branch",
            "main",
            "--message",
            "chore: files",
            "--set-file",
            f"notes/note.txt={local}",
            "--delete",
            "old.txt",
        ]
    )

    payload = json.loads(capsys.readouterr().out)
    assert exit_code == cli.EXIT_OK
    assert payload["verified"] is True


def test_commit_command_accepts_a_binary_file(cli_app, tmp_path, capsys):
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"\x89PNG\x00")

    exit_code = cli.main(
        [
            "commit",
            "--repo",
            "kirasync2748/demo",
            "--branch",
            "main",
            "--message",
            "chore: artwork",
            "--set-file",
            f"public/logos/logo.png={logo}",
        ]
    )

    assert exit_code == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["verified"] is True


def test_module_entry_point(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["kirasync-bot", "--version"])

    with pytest.raises(SystemExit) as exc:
        runpy.run_module("kirasync_bot", run_name="__main__")

    assert exc.value.code == 0
    assert "kirasync-bot" in capsys.readouterr().out


def test_bad_set_argument_exits_with_code_1(cli_app, capsys):
    exit_code = cli.main(
        [
            "commit",
            "--repo",
            "kirasync2748/demo",
            "--branch",
            "main",
            "--message",
            "chore: bad",
            "--set",
            "no-equals-sign",
        ]
    )

    assert exit_code == cli.EXIT_ERROR
    assert "PATH=CONTENT" in capsys.readouterr().err


def test_doctor_strict_exits_1_when_warnings_present(cli_app, fake, capsys):
    fake.installations.clear()

    assert cli.main(["doctor", "--strict"]) == cli.EXIT_ERROR
    payload = json.loads(capsys.readouterr().out)
    assert payload["warnings"]


def test_doctor_strict_exits_0_when_clean(cli_app, capsys):
    assert cli.main(["doctor", "--strict"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["warnings"] == []


def test_verify_require_bot_passes_for_bot_commit(cli_app, fake, capsys):
    cli.main(
        [
            "commit",
            "--repo",
            "kirasync2748/demo",
            "--branch",
            "main",
            "--message",
            "chore: bot",
            "--set",
            "a.txt=1",
        ]
    )
    sha = json.loads(capsys.readouterr().out)["sha"]

    assert cli.main(["verify", "--repo", "kirasync2748/demo", "--sha", sha, "--require-bot"]) == 0


def test_verify_require_bot_rejects_non_bot_verified_commit(cli_app, fake, capsys):
    head = fake.refs[("kirasync2748/demo", "heads/main")]
    fake.commits[head]["verification"]["verified"] = True
    fake.commits[head]["verification"]["reason"] = "valid"

    exit_code = cli.main(["verify", "--repo", "kirasync2748/demo", "--sha", head, "--require-bot"])

    assert exit_code == cli.EXIT_UNVERIFIED
    assert "expected kirasync2748[bot]" in capsys.readouterr().err


def test_empty_set_file_path_exits_with_code_1(cli_app, capsys):
    exit_code = cli.main(
        [
            "commit",
            "--repo",
            "kirasync2748/demo",
            "--branch",
            "main",
            "--message",
            "chore: bad",
            "--set-file",
            "a.txt=",
        ]
    )

    assert exit_code == cli.EXIT_ERROR
    assert "PATH=LOCAL_FILE" in capsys.readouterr().err


def test_commit_without_changes_exits_with_code_1(cli_app, capsys):
    exit_code = cli.main(
        [
            "commit",
            "--repo",
            "kirasync2748/demo",
            "--branch",
            "main",
            "--message",
            "chore: empty",
        ]
    )

    assert exit_code == cli.EXIT_ERROR
    assert "at least one" in capsys.readouterr().err
