"""Command line entry point used by the example workflows.

Exit codes are meaningful so a workflow fails for the right reason:

* ``0`` success
* ``1`` unexpected error
* ``2`` configuration problem (missing/invalid App ID or private key)
* ``3`` signature/identity verification failure (fail closed)
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from . import __version__
from .app import GitHubApp
from .commits import FileChange
from .errors import ConfigurationError, KirasyncError, UnverifiedCommitError

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CONFIG = 2
EXIT_UNVERIFIED = 3


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kirasync-bot",
        description="Authenticate as the kirasync2748 GitHub App and create verified bot commits.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    doctor = sub.add_parser("doctor", help="Verify credentials, bot identity and installations.")
    doctor.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 when doctor reports any warnings.",
    )

    sub.add_parser("installations", help="List installations of the App.")

    repos = sub.add_parser("repos", help="List repositories an installation can access.")
    repos.add_argument("--installation-id", type=int, required=True)

    commit = sub.add_parser("commit", help="Create a verified commit on any repository.")
    commit.add_argument("--repo", required=True, help="owner/name")
    commit.add_argument("--branch", required=True, help="Target branch (created if missing).")
    commit.add_argument("--message", required=True, help="Commit message.")
    commit.add_argument(
        "--set",
        dest="sets",
        action="append",
        default=[],
        metavar="PATH=CONTENT",
        help="Write a file with inline content. Repeatable.",
    )
    commit.add_argument(
        "--set-file",
        dest="set_files",
        action="append",
        default=[],
        metavar="PATH=LOCAL_FILE",
        help="Write a file from a local path, text or binary. Repeatable.",
    )
    commit.add_argument(
        "--delete",
        dest="deletes",
        action="append",
        default=[],
        metavar="PATH",
        help="Delete a file. Repeatable.",
    )
    commit.add_argument("--base-branch", default=None, help="Branch to fork from if target is new.")
    commit.add_argument("--expected-head", default=None, help="Fail if the branch moved.")
    commit.add_argument("--installation-id", type=int, default=None)

    verify = sub.add_parser("verify", help="Ask GitHub whether a commit is verified.")
    verify.add_argument("--repo", required=True, help="owner/name")
    verify.add_argument("--sha", required=True)
    verify.add_argument("--installation-id", type=int, default=None)
    verify.add_argument(
        "--require-bot",
        action="store_true",
        help="Exit with code 3 unless the verified commit is also attributed to this App bot.",
    )

    return parser


def _collect_changes(args: argparse.Namespace) -> list[FileChange]:
    changes: list[FileChange] = []
    for item in args.sets:
        path, sep, content = item.partition("=")
        if not sep:
            raise ValueError(f"--set expects PATH=CONTENT, got {item!r}")
        changes.append(FileChange.write(path, content))
    for item in args.set_files:
        path, sep, local = item.partition("=")
        if not sep or not local:
            raise ValueError(f"--set-file expects PATH=LOCAL_FILE, got {item!r}")
        changes.append(FileChange.from_path(path, local))
    for path in args.deletes:
        changes.append(FileChange.delete(path))
    if not changes:
        raise ValueError("provide at least one --set, --set-file or --delete")
    return changes


def _run(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    with GitHubApp.from_env() as app:
        if args.command == "doctor":
            report = app.doctor()
            exit_code = EXIT_ERROR if (args.strict and report["warnings"]) else EXIT_OK
            return report, exit_code
        if args.command == "installations":
            return {"installations": [item.as_dict() for item in app.installations.list()]}, EXIT_OK
        if args.command == "repos":
            repositories = app.repositories.list(args.installation_id)
            return {"repositories": [repo.as_dict() for repo in repositories]}, EXIT_OK
        if args.command == "commit":
            result = app.commit(
                repository=args.repo,
                branch=args.branch,
                message=args.message,
                changes=_collect_changes(args),
                base_branch=args.base_branch,
                expected_head=args.expected_head,
                installation_id=args.installation_id,
            )
            return result.as_dict(), EXIT_OK
        if args.command == "verify":
            report = app.committer.verify_commit(
                repository=args.repo, sha=args.sha, installation_id=args.installation_id
            )
            if not report["verified"]:
                raise UnverifiedCommitError(
                    sha=args.sha, reason=report["verification_reason"], landed=True
                )
            if args.require_bot:
                bot_login = app.identity().login
                attributed = report["attributed_to"]
                if not report["matches_bot"] or (attributed and attributed != bot_login):
                    actual = attributed or report["author"] or "<unknown>"
                    raise UnverifiedCommitError(
                        sha=args.sha,
                        reason=f"commit belongs to {actual}, expected {bot_login}",
                        landed=True,
                    )
            return report, EXIT_OK
    raise ValueError(f"unknown command {args.command!r}")


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        result, exit_code = _run(args)
    except ConfigurationError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except UnverifiedCommitError as exc:
        print(f"unverified commit: {exc}", file=sys.stderr)
        return EXIT_UNVERIFIED
    except (KirasyncError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(json.dumps(result, indent=2, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
