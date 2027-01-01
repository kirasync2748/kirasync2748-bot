"""The commit module: verified commits, fail-closed verification, concurrency."""

from __future__ import annotations

import base64

import pytest

from kirasync_bot import FileChange, parse_repository
from kirasync_bot.errors import (
    CommitConflictError,
    EmptyCommitError,
    InstallationNotFoundError,
    UnverifiedCommitError,
)


def _commit(app, **overrides):
    options = {
        "repository": "kirasync2748/demo",
        "branch": "main",
        "message": "chore: automated update",
        "changes": [FileChange.write("bot.txt", "hello from the bot\n")],
    }
    options.update(overrides)
    return app.commit(**options)


# -- the happy path --------------------------------------------------------


def test_commit_is_verified_and_attributed_to_the_bot(app, fake):
    result = _commit(app)

    assert result.verified is True
    assert result.verification_reason == "valid"
    assert result.author_login == "kirasync2748[bot]"
    assert result.author_email == (f"{fake.bot_user_id}+kirasync2748[bot]@users.noreply.github.com")
    assert fake.refs[("kirasync2748/demo", "heads/main")] == result.sha


def test_commit_request_sends_no_author_committer_or_signature(app, fake):
    _commit(app)

    assert len(fake.commit_requests) == 1
    assert set(fake.commit_requests[0]) == {"message", "tree", "parents"}


def test_commit_scopes_the_token_to_the_single_repository(app, fake):
    _commit(app)

    assert fake.token_requests
    assert all(request["repositories"] == ["demo"] for request in fake.token_requests)


def test_commit_audit_trail_has_no_secrets(app, fake, audit_stream):
    result = _commit(app)
    log = audit_stream.getvalue()

    assert "commit.created" in log
    assert "commit.verified" in log
    assert result.sha in log
    assert "ghs_" not in log


# -- fail-closed verification ---------------------------------------------


def test_unverified_commit_fails_closed_without_moving_the_ref(app, fake):
    head_before = fake.refs[("kirasync2748/demo", "heads/main")]
    fake.sign_commits = False

    with pytest.raises(UnverifiedCommitError) as exc:
        _commit(app)

    assert exc.value.landed is False
    assert fake.ref_updates == []
    assert fake.refs[("kirasync2748/demo", "heads/main")] == head_before


def test_identity_mismatch_fails_closed(app, fake):
    fake.bot_author_override = ("somebody-else", "somebody@example.com")

    with pytest.raises(UnverifiedCommitError) as exc:
        _commit(app)

    assert "somebody-else" in str(exc.value)
    assert fake.ref_updates == []


def test_remote_confirmation_failure_fails_the_run(app_factory, fake):
    instance = app_factory()
    fake.remote_verified = False

    with pytest.raises(UnverifiedCommitError) as exc:
        _commit(instance)

    assert exc.value.landed is True
    assert "on the branch" in str(exc.value)


def test_confirmation_can_be_skipped_but_the_commit_is_still_verified(app_factory):
    instance = app_factory(confirm=False)

    assert _commit(instance).verified is True


# -- no empty commits ------------------------------------------------------


def test_identical_content_is_not_committed_twice(app, fake):
    _commit(app)

    with pytest.raises(EmptyCommitError, match="empty commits"):
        _commit(app)

    assert len(fake.commit_requests) == 1


def test_empty_message_is_rejected(app):
    with pytest.raises(ValueError, match="message"):
        _commit(app, message="   ")


def test_missing_changes_are_rejected(app):
    with pytest.raises(ValueError, match="file change"):
        _commit(app, changes=[])


# -- concurrency -----------------------------------------------------------


def test_branch_movement_is_retried(app_factory, fake):
    instance = app_factory()
    fake.conflicts_before_success = 1

    result = _commit(instance)

    assert result.attempts == 2
    assert len(fake.ref_updates) == 1


def test_persistent_conflict_gives_up_with_a_clear_error(app_factory, fake):
    instance = app_factory(max_attempts=2)
    fake.conflicts_before_success = 10

    with pytest.raises(CommitConflictError, match="after 2 attempts"):
        _commit(instance)

    assert fake.ref_updates == []


def test_expected_head_guard_writes_nothing(app, fake):
    with pytest.raises(CommitConflictError, match="nothing was written"):
        _commit(app, expected_head="0" * 40)

    assert fake.tree_requests == []


# -- branches and file operations -----------------------------------------


def test_new_branch_is_created_from_the_default_branch(app, fake):
    result = _commit(app, branch="automation/nightly")

    assert result.created_branch is True
    assert result.verified is True
    assert fake.ref_creations[0]["ref"] == "refs/heads/automation/nightly"


def test_existing_branch_is_updated(app, fake):
    _commit(app, branch="automation/nightly")
    second = _commit(app, branch="automation/nightly", changes=[FileChange.write("b.txt", "b")])

    assert second.created_branch is False
    assert len(fake.ref_creations) == 1
    assert len(fake.ref_updates) == 1


def test_delete_entry_removes_the_file(app, fake):
    _commit(
        app,
        changes=[FileChange.write("a.txt", "1"), FileChange.write("b.txt", "2")],
    )

    result = _commit(app, changes=[FileChange.delete("a.txt")])

    tree = fake.trees[result.tree_sha]
    assert "a.txt" not in tree
    assert "b.txt" in tree


def test_duplicate_paths_keep_the_last_change(app, fake):
    result = _commit(
        app,
        changes=[FileChange.write("x.txt", "1"), FileChange.write("x.txt", "2")],
    )

    assert fake.trees[result.tree_sha]["x.txt"][0] == "2"
    assert len(fake.tree_requests[0]["tree"]) == 1


def test_binary_change_is_uploaded_as_a_blob(app, fake):
    png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"

    result = _commit(app, changes=[FileChange.write_bytes("public/logos/one.png", png)])

    assert result.verified is True
    assert fake.blob_requests == [
        {"content": base64.b64encode(png).decode("ascii"), "encoding": "base64"}
    ]
    entry = fake.tree_requests[0]["tree"][0]
    assert entry["path"] == "public/logos/one.png"
    assert entry["type"] == "blob"
    assert "content" not in entry
    assert fake.blobs[entry["sha"]] == png


def test_from_path_keeps_text_inline_and_encodes_the_rest(tmp_path):
    index = tmp_path / "channels_index.json"
    index.write_text('{"channels": []}', encoding="utf-8")
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"\x89PNG\x00\xff")

    inline = FileChange.from_path("channels/channels_index.json", index)
    binary = FileChange.from_path("public/logos/logo.png", logo)

    assert inline == FileChange.write("channels/channels_index.json", '{"channels": []}')
    assert binary.binary is True
    assert base64.b64decode(binary.content) == b"\x89PNG\x00\xff"


def test_binary_change_needs_a_blob_upload():
    with pytest.raises(ValueError, match="needs a blob upload"):
        FileChange.write_bytes("public/logos/logo.png", b"\x89PNG").tree_entry()


# -- multiple repositories, one App ---------------------------------------


def test_verify_commit_reports_the_bot(app):
    result = _commit(app)

    report = app.committer.verify_commit(repository="kirasync2748/demo", sha=result.sha)

    assert report["verified"] is True
    assert report["attributed_to"] == "kirasync2748[bot]"
    assert report["matches_bot"] is True


def test_explicit_installation_id_skips_discovery(app, fake):
    result = _commit(app, installation_id=42)

    assert result.verified is True
    assert fake.ref_updates[0]["repository"] == "kirasync2748/demo"


def test_one_app_commits_to_several_independent_repositories(app, fake):
    fake.add_installation(77, account="kirasync2748")
    fake.add_repository("kirasync2748/second", installation_id=77)

    first = _commit(app, repository="kirasync2748/demo")
    second = _commit(app, repository="kirasync2748/second")

    assert first.sha != second.sha
    assert {request["installation_id"] for request in fake.token_requests} == {42, 77}
    assert fake.refs[("kirasync2748/second", "heads/main")] == second.sha


# -- argument validation ---------------------------------------------------


@pytest.mark.parametrize(
    "value",
    ["demo", "a/b/c", "../x", "owner/", "/repo", "own er/repo", ""],
)
def test_invalid_repository_names_are_rejected(value):
    with pytest.raises(ValueError):
        parse_repository(value)


def test_repository_without_an_installation_is_rejected(app):
    with pytest.raises(InstallationNotFoundError):
        _commit(app, repository="kirasync2748/not-installed")


def test_file_change_rejects_path_traversal():
    with pytest.raises(ValueError):
        FileChange.write("../escape.txt", "x")


def test_file_change_rejects_unknown_modes():
    with pytest.raises(ValueError):
        FileChange.write("run.sh", "x", mode="777")


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "   ",
        "/abs.txt",
        "dir/",
        "a//b.txt",
        ".",
        "./a.txt",
        "../escape.txt",
        "a\\b.txt",
        ".git/config",
        "bad\x00name.txt",
    ],
)
def test_file_change_rejects_invalid_paths(bad_path):
    with pytest.raises(ValueError, match="invalid repository path"):
        FileChange.write(bad_path, "x")


@pytest.mark.parametrize(
    "bad_branch",
    [
        "refs/heads/main",
        "/main",
        "-bad",
        "branch/",
        "branch.",
        "branch.lock",
        "a..b",
        "a//b",
        "a@{b}",
        "has space",
        "bad~name",
        "bad:name",
        "bad*name",
    ],
)
def test_invalid_branch_names_are_rejected(app, bad_branch):
    with pytest.raises(ValueError, match="invalid branch name"):
        _commit(app, branch=bad_branch)


def test_expected_head_mismatch_uploads_no_blobs(app, fake):
    png = b"\x89PNG\r\n\x1a\n"
    with pytest.raises(CommitConflictError, match="nothing was written"):
        _commit(
            app,
            changes=[FileChange.write_bytes("logo.png", png)],
            expected_head="0" * 40,
        )

    assert fake.blob_requests == []
    assert fake.tree_requests == []


def test_binary_blobs_are_cached_across_retries(app_factory, fake):
    instance = app_factory()
    fake.conflicts_before_success = 1
    png = b"\x89PNG\r\n\x1a\n\x01\x02"

    result = _commit(instance, changes=[FileChange.write_bytes("logo.png", png)])

    assert result.attempts == 2
    assert len(fake.blob_requests) == 1


def test_empty_repository_409_raises_commit_conflict(app_factory, fake):
    import httpx

    from kirasync_bot import AppCredentials, AuditLogger, GitHubApp, Settings

    def handler(request: httpx.Request) -> httpx.Response:
        if "/git/ref/heads/" in str(request.url):
            return httpx.Response(409, json={"message": "Git Repository is empty."})
        return fake.handler(request)

    instance = app_factory()
    settings = Settings(
        credentials=AppCredentials(
            app_id=fake.app_id, private_key=instance.settings.credentials.private_key
        ),
        api_url="https://api.github.com",
    )
    with (
        GitHubApp(
            settings,
            transport=httpx.MockTransport(handler),
            audit=AuditLogger(enabled=False),
            sleep=lambda _seconds: None,
        ) as custom_app,
        pytest.raises(CommitConflictError, match="empty"),
    ):
        _commit(custom_app)


def test_confirm_on_remote_handles_null_author_without_crashing(app, fake):
    import httpx

    from kirasync_bot import AppCredentials, AuditLogger, GitHubApp, Settings

    def handler(request: httpx.Request) -> httpx.Response:
        response = fake.handler(request)
        if (
            request.method == "GET"
            and "/commits/" in str(request.url)
            and "/git/" not in str(request.url)
        ):
            payload = response.json()
            payload["author"] = None
            return httpx.Response(response.status_code, json=payload)
        return response

    settings = Settings(
        credentials=AppCredentials(
            app_id=fake.app_id, private_key=app.settings.credentials.private_key
        ),
        api_url="https://api.github.com",
    )
    with GitHubApp(
        settings,
        transport=httpx.MockTransport(handler),
        audit=AuditLogger(enabled=False),
        sleep=lambda _seconds: None,
    ) as custom_app:
        result = _commit(custom_app)

    assert result.verified is True


def test_confirm_on_remote_rejects_mismatched_remote_committer(app, fake):
    import httpx

    from kirasync_bot import AppCredentials, AuditLogger, GitHubApp, Settings

    def handler(request: httpx.Request) -> httpx.Response:
        response = fake.handler(request)
        if (
            request.method == "GET"
            and "/commits/" in str(request.url)
            and "/git/" not in str(request.url)
        ):
            payload = response.json()
            payload["commit"]["committer"] = {"name": "evil", "email": "evil@example.com"}
            return httpx.Response(response.status_code, json=payload)
        return response

    settings = Settings(
        credentials=AppCredentials(
            app_id=fake.app_id, private_key=app.settings.credentials.private_key
        ),
        api_url="https://api.github.com",
    )
    with (
        GitHubApp(
            settings,
            transport=httpx.MockTransport(handler),
            audit=AuditLogger(enabled=False),
            sleep=lambda _seconds: None,
        ) as custom_app,
        pytest.raises(UnverifiedCommitError, match="remote committer"),
    ):
        _commit(custom_app)


def test_verify_commit_rejects_blank_sha(app):
    with pytest.raises(ValueError, match="sha"):
        app.committer.verify_commit(repository="kirasync2748/demo", sha="   ")


def test_github_signing_identity_is_rejected_as_author(app, fake):
    fake.bot_author_override = ("GitHub", "noreply@github.com")

    with pytest.raises(UnverifiedCommitError, match="author is"):
        _commit(app)

    assert fake.ref_updates == []


def test_spoofed_github_committer_email_is_rejected(app, fake):
    import httpx

    from kirasync_bot import AppCredentials, AuditLogger, GitHubApp, Settings

    def handler(request: httpx.Request) -> httpx.Response:
        response = fake.handler(request)
        if request.method == "POST" and request.url.path.endswith("/git/commits"):
            payload = response.json()
            payload["committer"] = {"name": "GitHub", "email": "spoof@example.com"}
            return httpx.Response(response.status_code, json=payload)
        return response

    settings = Settings(
        credentials=AppCredentials(
            app_id=fake.app_id, private_key=app.settings.credentials.private_key
        ),
        api_url="https://api.github.com",
    )
    with (
        GitHubApp(
            settings,
            transport=httpx.MockTransport(handler),
            audit=AuditLogger(enabled=False),
            sleep=lambda _seconds: None,
        ) as custom_app,
        pytest.raises(UnverifiedCommitError, match="committer is"),
    ):
        _commit(custom_app)


def test_bot_committer_is_also_accepted(app, fake):
    import httpx

    from kirasync_bot import AppCredentials, AuditLogger, GitHubApp, Settings

    bot_committer = {
        "name": "kirasync2748[bot]",
        "email": f"{fake.bot_user_id}+kirasync2748[bot]@users.noreply.github.com",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        response = fake.handler(request)
        if request.method == "POST" and request.url.path.endswith("/git/commits"):
            payload = response.json()
            payload["committer"] = bot_committer
            return httpx.Response(response.status_code, json=payload)
        if (
            request.method == "GET"
            and "/commits/" in str(request.url)
            and "/git/" not in str(request.url)
        ):
            payload = response.json()
            payload["commit"]["committer"] = bot_committer
            return httpx.Response(response.status_code, json=payload)
        return response

    settings = Settings(
        credentials=AppCredentials(
            app_id=fake.app_id, private_key=app.settings.credentials.private_key
        ),
        api_url="https://api.github.com",
    )
    with GitHubApp(
        settings,
        transport=httpx.MockTransport(handler),
        audit=AuditLogger(enabled=False),
        sleep=lambda _seconds: None,
    ) as custom_app:
        result = _commit(custom_app)

    assert result.verified is True
