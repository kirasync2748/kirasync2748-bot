"""Commit a single file to any repository the App is installed on.

    KIRASYNC_APP_ID=123456 KIRASYNC_PRIVATE_KEY_FILE=./app.pem \
        python examples/commit_file.py kirasync2748/demo
"""

from __future__ import annotations

import sys

from kirasync_bot import FileChange, GitHubApp


def main(repository: str) -> None:
    with GitHubApp.from_env() as app:
        result = app.commit(
            repository=repository,
            branch="automation/heartbeat",
            message="chore: update automation heartbeat",
            changes=[FileChange.write("automation/heartbeat.txt", "ok\n")],
        )
        print(
            f"{result.full_name}@{result.branch} {result.sha} "
            f"verified={result.verified} author={result.author_login}"
        )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: commit_file.py owner/name")
    main(sys.argv[1])
