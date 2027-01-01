<div align="center">

<img src="docs/assets/kirasync-bot.png" alt="kirasync-bot" width="210" />

# kirasync-bot

**GitHub App toolkit for cryptographically verified bot commits via the Git Database REST API.**

[![CI](https://github.com/kirasync2748/kirasync2748-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/kirasync2748/kirasync2748-bot/actions/workflows/ci.yml)
[![Docs](https://img.shields.io/badge/docs-GitHub%20Pages-ea580c?logo=materialformkdocs&logoColor=white)](https://kirasync2748.github.io/kirasync2748-bot/)
[![Python](https://img.shields.io/badge/python-%E2%89%A53.14-3776ab?logo=python&logoColor=white)](pyproject.toml)
[![API](https://img.shields.io/badge/API-Git%20Database%20REST-181717?logo=github&logoColor=white)](https://docs.github.com/en/rest/git/commits)
[![Security Policy](https://img.shields.io/badge/security-SECURITY.md-16a34a)](SECURITY.md)

[Documentation](https://kirasync2748.github.io/kirasync2748-bot/) · [Cookbook](docs/cookbook.md) · [Quick Start](#quick-start) · [CLI](#command-line) · [Python SDK](#python-sdk) · [GitHub Actions](#github-actions) · [Security](SECURITY.md)

</div>

---

`kirasync-bot` is a typed Python package and CLI that authenticates as a GitHub App and creates commits that GitHub signs itself and marks as **Verified** — attributed to the App's bot account (`<app-slug>[bot]`), with no personal access tokens, no GPG keys, and no `git` subprocesses.

Built once so any repository or scheduled automation can reuse the same App, the same credentials, and the same fail-closed commit path.

## Why the Git Database REST API?

Pushing with `git push` using a GitHub App installation token creates **unverified** commits. GitHub signs a bot commit only when it is created through the REST API **while authenticated as the App** and **without** any custom `author`, `committer`, or `signature` fields.

| Method | GitHub Verified Badge? | Notes |
| --- | :---: | --- |
| `git push` with an installation token | No | Commits are not signed by GitHub |
| `git push` with a bot GPG key | No | Bot accounts cannot register GPG keys |
| `POST /git/commits` with custom `author` / `committer` | No | Custom identity disables automatic signing |
| **`POST /git/trees` → `POST /git/commits` → `PATCH /git/refs`** | **Yes** | Omit `author`, `committer`, and `signature` so GitHub signs it |

```mermaid
flowchart LR
    A["App JWT<br/>(RS256 · 9m)"] --> B["Installation Token<br/>(scoped to 1 repo)"]
    B --> C["POST /git/trees<br/>(base_tree + changes)"]
    C --> D["POST /git/commits<br/>(no author/committer/sig)"]
    D --> E{"verification.verified<br/>== true?"}
    E -- "No" --> F["Fail closed<br/>(exit code 3 · nothing pushed)"]
    E -- "Yes" --> G["PATCH /git/refs<br/>(force: false)"]
    G --> H["Confirm remote commit<br/>GET /commits/{sha}"]
```

## Key Guarantees

- **Fail-closed verification** — checks `verification.verified` and bot identity *before* moving the branch ref, and confirms again after it lands. Never falls back to an unsigned push.
- **No PATs or subprocesses** — zero `GITHUB_TOKEN` writes, zero `ghp_` tokens, zero `git` shell execution.
- **Least-privilege credentials** — short-lived RS256 App JWTs (9 min) exchanged for per-repository installation tokens (1 hr, cached in memory only).
- **Safe concurrent updates** — non-forced ref updates (`force: false`), automatic rebuild/retry on race conditions, optional `--expected-head` guard, and empty-commit rejection.
- **Redacted audit trail** — structured JSON lines on `stderr` with automatic scrubbing for tokens, PEM keys, and JWTs.
- **Binary & text support** — UTF-8 files go inline in the tree; binary files are uploaded as deduplicated base64 blobs automatically.

## Requirements

- **Python** `>=3.14`
- **GitHub App** with these exact repository permissions:
  - `Contents: Read and write`
  - `Metadata: Read-only`
- The App **installed** on every target repository (or **All repositories** on the account)

> **Public vs. private:** No code changes are required if this repository or your GitHub App is switched between private and public. All account, App slug, bot identity, and repository details are resolved dynamically at runtime.

## Quick Start

### 1. Install

```bash
# Runtime package
python -m pip install .

# Or install editable with dev & docs tooling
python -m pip install -e ".[dev,docs]"
```

### 2. Configure Environment Variables

| Variable | Required | Default | Description |
| --- | :---: | --- | --- |
| `KIRASYNC_APP_ID` | Yes | — | Numeric GitHub App ID (not the Client ID) |
| `KIRASYNC_PRIVATE_KEY` | One of two | — | Full PEM private key (real or `\n`-escaped newlines) |
| `KIRASYNC_PRIVATE_KEY_FILE` | One of two | — | Path to the `.pem` private key file |
| `KIRASYNC_APP_SLUG` | No | `GET /app` | Skip the `/app` lookup when resolving `<slug>[bot]` |
| `KIRASYNC_IDENTITY_TOKEN` | No | None | Optional short-lived token (e.g. `${{ github.token }}`) for authenticated `GET /users/{slug}[bot]` lookup to avoid unauthenticated rate limits |
| `GITHUB_API_URL` | No | `https://api.github.com` | Base URL for GitHub Enterprise Server |

### 3. Verify Your Setup

```bash
export KIRASYNC_APP_ID=123456
export KIRASYNC_PRIVATE_KEY_FILE="$HOME/.config/kirasync/app.pem"

kirasync-bot doctor
```

A zero exit code with empty `warnings` confirms your credentials, bot account identity, and active installations. Pass `--strict` to fail if any warning is present.

## Command Line

Every command writes structured JSON to `stdout`, audit records to `stderr`, and uses meaningful exit codes.

```bash
# Health check (credentials, bot identity, installations)
kirasync-bot doctor --strict

# List installations and reachable repositories
kirasync-bot installations
kirasync-bot repos --installation-id 42

# Create a verified commit (text, binary files, and deletions)
kirasync-bot commit \
  --repo owner/repo \
  --branch automation/update \
  --message "chore: refresh generated report" \
  --set "status.txt=ok" \
  --set-file "data/index.json=./index.json" \
  --delete "data/legacy.json"

# Confirm a commit is verified and attributed to this App bot
kirasync-bot verify --repo owner/repo --sha <commit-sha> --require-bot
```

| Exit Code | Meaning |
| :---: | --- |
| `0` | Success |
| `1` | Unexpected error, invalid arguments, or warning with `doctor --strict` |
| `2` | Configuration error (missing/invalid App ID or private key) |
| `3` | Verification failure (commit is unverified or not attributed to this bot) |

## Python SDK

```python
from kirasync_bot import FileChange, GitHubApp

with GitHubApp.from_env() as app:
    result = app.commit(
        repository="owner/repo",
        branch="automation/update",
        message="chore: refresh report",
        changes=[
            FileChange.write("report.txt", "hello\n"),
            FileChange.from_path("assets/logo.png", "./logo.png"),
            FileChange.delete("old-report.txt"),
        ],
    )

print(result.sha, result.verified, result.author_login)
```

Runnable scripts are available in [`examples/commit_file.py`](examples/commit_file.py) and [`examples/multi_repository.py`](examples/multi_repository.py).

## GitHub Actions

### Option A — Reusable Workflow

Call [`.github/workflows/reusable-verified-commit.yml`](.github/workflows/reusable-verified-commit.yml) from any repository where the App is installed:

```yaml
permissions:
  contents: read

jobs:
  commit:
    uses: kirasync2748/kirasync2748-bot/.github/workflows/reusable-verified-commit.yml@main
    with:
      repository: ${{ github.repository }}
      branch: automation/update
      message: "chore: automated update"
      path: automation/status.txt
      content: "updated"
    secrets: inherit
```

The reusable workflow automatically sets `KIRASYNC_IDENTITY_TOKEN: ${{ github.token }}` for the bot-user lookup and runs `kirasync-bot verify --require-bot` afterwards.

- If `kirasync2748/kirasync2748-bot` is **public**, the default `github.token` can check out the toolkit automatically.
- If it is **private**, also pass `toolkit_token: ${{ secrets.TOOLKIT_READ_TOKEN }}`.

### Option B — Direct Checkout (Multi-file / Custom Jobs)

Check out this repository, install it, and invoke the Python SDK or CLI inside your job. When this repository is public, `token:` is optional. Adding `KIRASYNC_IDENTITY_TOKEN: ${{ github.token }}` prevents hitting unauthenticated GitHub API rate limits on shared runners.

```yaml
- name: Checkout kirasync2748-bot toolkit
  uses: actions/checkout@v7
  with:
    repository: kirasync2748/kirasync2748-bot
    ref: main
    path: _kirasync_bot
    persist-credentials: false

- name: Install kirasync-bot
  run: |
    python3 -m pip install ./_kirasync_bot
    rm -rf _kirasync_bot
```

## Permissions

The App requests only the minimum permissions defined in [`REQUIRED_REPOSITORY_PERMISSIONS`](src/kirasync_bot/config.py#L27):

- `Contents: Read and write` — create blobs, trees, commits, and update refs.
- `Metadata: Read-only` — required by GitHub for every GitHub App.

All other permissions stay at **No access**, and webhooks remain disabled.

## Documentation

The full documentation portal is built with MkDocs Material:

- **Live site:** [kirasync2748.github.io/kirasync2748-bot](https://kirasync2748.github.io/kirasync2748-bot/) (enable **Settings → Pages → Source: GitHub Actions**)
- **Docs home:** [`docs/index.md`](docs/index.md) — setup, verified commits, CLI, SDK, GitHub Actions, and troubleshooting
- **Cookbook:** [`docs/cookbook.md`](docs/cookbook.md) — how it was built & why, how to fork it for your own account, and 8 copy-paste recipes

Preview it locally:

```bash
python -m pip install -e ".[docs]"
mkdocs serve
```

## Development

Run the full CI check suite (`ruff`, `mypy`, `pytest` with 90%+ coverage, `pip-audit --strict`, and `mkdocs build --strict`):

```bash
./scripts/check.sh        # Linux / macOS
./scripts/check.ps1       # Windows PowerShell
```

## Security

See [`SECURITY.md`](SECURITY.md) for the full credential model, threat model, audit log format, key rotation steps, and vulnerability reporting instructions.
