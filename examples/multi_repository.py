"""Run the same automation across every writable repository of an installation.

Each repository is an independent workflow: its own installation token (scoped
to that repository), its own branch, its own retry budget. A failure in one
repository is reported and does not stop the others.

    KIRASYNC_APP_ID=123456 KIRASYNC_PRIVATE_KEY_FILE=./app.pem \
        python examples/multi_repository.py 42
"""

from __future__ import annotations

import sys

from kirasync_bot import FileChange, GitHubApp, KirasyncError


def main(installation_id: int) -> None:
    failures = 0
    with GitHubApp.from_env() as app:
        for repository in app.repositories.list(installation_id):
            if not repository.can_push or repository.archived:
                print(f"skip {repository.full_name} (not writable)")
                continue
            try:
                result = app.commit(
                    repository=repository.full_name,
                    branch=repository.default_branch,
                    message="chore: weekly automation heartbeat",
                    changes=[
                        FileChange.write("automation/heartbeat.txt", "ok\n"),
                    ],
                )
            except KirasyncError as exc:
                failures += 1
                print(f"FAIL {repository.full_name}: {type(exc).__name__}: {exc}")
                continue
            print(
                f"ok   {result.full_name}@{result.branch} {result.sha} verified={result.verified}"
            )

    if failures:
        raise SystemExit(f"{failures} repository workflow(s) failed")


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        raise SystemExit("usage: multi_repository.py <installation id>")
    main(int(sys.argv[1]))
