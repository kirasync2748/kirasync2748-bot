---
title: kirasync-bot Documentation
hide:
  - navigation
---

<div class="kb-hero" markdown>
<img class="kb-hero-avatar" src="assets/kirasync-bot.png" alt="kirasync-bot" />
<div class="kb-eyebrow">GitHub App Toolkit &middot; v1.0.0 &middot; Python 3.14+</div>

# Verified commits from your GitHub App

<p class="kb-subtitle">
  Authenticate as a GitHub App and write cryptographically signed commits through the
  Git Database REST API. Every commit carries GitHub's <strong>Verified</strong> badge,
  attributed to <code>&lt;app-slug&gt;[bot]</code> — with zero personal access tokens,
  zero GPG keys, and zero <code>git</code> subprocesses.
</p>

<div class="kb-actions">
  <a class="kb-btn kb-btn-primary" href="#quick-start">Quick Start</a>
  <a class="kb-btn kb-btn-secondary" href="cookbook/">Cookbook &amp; Fork Guide</a>
  <a class="kb-btn kb-btn-ghost" href="https://github.com/kirasync2748/kirasync2748-bot">GitHub &nearr;</a>
</div>

<div class="kb-stats">
  <div class="kb-stat">
    <span class="kb-stat-value">0</span>
    <span class="kb-stat-label">PATs or shell calls</span>
  </div>
  <div class="kb-stat">
    <span class="kb-stat-value">2</span>
    <span class="kb-stat-label">App permissions</span>
  </div>
  <div class="kb-stat">
    <span class="kb-stat-value">9 min</span>
    <span class="kb-stat-label">Max JWT lifetime</span>
  </div>
  <div class="kb-stat">
    <span class="kb-stat-value">Fail-closed</span>
    <span class="kb-stat-label">Signature enforcement</span>
  </div>
</div>
</div>

<div class="grid cards kb-nav-cards" markdown>

-   :material-rocket-launch-outline: **Quick Start**

    Install the package, configure your environment variables, and run `kirasync-bot doctor` to verify credentials in under a minute.

    [:octicons-arrow-right-24: Jump to Quick Start](#quick-start)

-   :material-shield-check-outline: **Verified Commits**

    Understand GitHub's bot signing rule, the 3-call Git Database API sequence, fail-closed checks, and important edge cases.

    [:octicons-arrow-right-24: How Verification Works](#how-verified-commits-work)

-   :material-console: **CLI & Python SDK**

    Complete reference for every command, flag, exit code, environment variable, and `FileChange` helper.

    [:octicons-arrow-right-24: Explore Reference](#command-line-reference)

-   :octicons-workflow-24: **GitHub Actions**

    Drop in the reusable workflow or install the toolkit directly in custom multi-file automation jobs.

    [:octicons-arrow-right-24: Automate Repositories](#github-actions-integration)

</div>

!!! info "Cookbook & Fork Guide — how it was built, why, and how to fork it"
    Want the full origin story, architecture breakdown, step-by-step instructions to **fork and run this bot on your own GitHub account**, and **8 copy-paste recipes** (including multi-file collectors, branch-first workflows, key rotation, and GHES)? **[Open the Cookbook →](cookbook.md)**

---

## Quick Start

Install `kirasync-bot`, point it at your GitHub App credentials, and run a self-check:

=== "Runtime install"

    ```bash
    python -m pip install .
    ```

=== "Development & docs"

    ```bash
    python -m pip install -e ".[dev,docs]"
    ```

Export your credentials and run `doctor`:

```bash
export KIRASYNC_APP_ID=123456
export KIRASYNC_PRIVATE_KEY_FILE="$HOME/.config/kirasync/app.pem"

kirasync-bot doctor
```

When `doctor` exits with `0` and reports an empty `warnings` array, your App identity, private key, and repository installations are ready for automation. Pass `--strict` in CI to fail if any warning is reported.

### What the package guarantees

- A commit reaches a branch **only** after GitHub reports `verification.verified: true` and matches the App's bot identity.
- Commit creation requests never include `author`, `committer`, or `signature`.
- Installation access tokens are scoped to a **single repository**, cached in memory, and refreshed before expiry.
- Tokens, private keys, and JWTs are automatically redacted from every audit log line.
- Nothing shells out to `git` or spawns a subprocess.
- The test suite runs against an in-memory GitHub API fake that enforces the exact same signing rule.

---

## How Verified Commits Work

This section documents the exact mechanism behind GitHub-signed bot commits so an unsigned path is never reintroduced.

### The signing rule

From GitHub Docs (*About commit signature verification → Signature verification for bots*):

> Organizations and GitHub Apps that require commit signing can use bots to sign commits. If a commit or tag has a bot signature that is cryptographically verifiable, GitHub marks the commit or tag as verified.
>
> Signature verification for bots will only work if the request is verified and authenticated as the GitHub App or bot and contains no custom author information, custom committer information, and no custom signature information, such as Commits API.

Three conditions must hold simultaneously:

1. The request is authenticated as the GitHub App with an **installation access token**.
2. The commit is created through the **GitHub REST API**.
3. The payload omits **`author`**, **`committer`**, and **`signature`**.

When all three hold, GitHub signs the commit with its own key, attributes `author` to `<slug>[bot]`, and sets `committer` to `GitHub <noreply@github.com>` (`web-flow`).

### What works and what doesn't

| Approach | Verified? | Why |
| --- | :---: | --- |
| `git push` with an installation token | <span class="kb-pill kb-pill-no">No</span> | Pushed commits are not signed by GitHub |
| `git push` with a bot GPG key | <span class="kb-pill kb-pill-no">No</span> | Bot accounts cannot upload GPG keys |
| `POST /git/commits` with `"author": {...}` | <span class="kb-pill kb-pill-no">No</span> | Custom author/committer fields disable signing |
| `PUT /repos/{owner}/{repo}/contents/{path}` | <span class="kb-pill kb-pill-warn">Single file</span> | Works only when custom author/committer are omitted |
| **`POST /git/trees` → `POST /git/commits` → `PATCH /git/refs`** | <span class="kb-pill kb-pill-ok">Yes</span> | Multi-file atomic commits with full GitHub signing |

!!! warning "Common mistake"
    Explicitly setting `author` to `kirasync2748[bot]` looks right on paper, but it **disables** GitHub's signing. Likewise, the `signature` field is for caller-supplied detached PGP signatures. Leave all three fields out and verify the response instead.

### Commit flow

```mermaid
flowchart LR
    A["Sign RS256 JWT<br/>(iat -60s · exp +9m)"] --> B["Mint Scoped Token<br/>(1 repository · 1h)"]
    B --> C["Resolve Branch Head<br/>& Check expected_head"]
    C --> D["Upload Binary Blobs<br/>(base64, deduplicated)"]
    D --> E["POST /git/trees<br/>(base_tree + entries)"]
    E --> F{"tree SHA<br/>changed?"}
    F -- "No" --> G["EmptyCommitError<br/>(no commit created)"]
    F -- "Yes" --> H["POST /git/commits<br/>(message, tree, parents)"]
    H --> I{"verified == true<br/>& bot matches?"}
    I -- "No" --> J["UnverifiedCommitError<br/>(ref NOT moved)"]
    I -- "Yes" --> K["PATCH /git/refs<br/>(force: false)"]
    K --> L["Confirm via<br/>GET /commits/{sha}"]
```

### The three core API calls

```text
1. POST /repos/{owner}/{repo}/git/trees
   { "base_tree": "<head commit tree>", "tree": [ ... ] }
   → { "sha": "<new tree>" }

2. POST /repos/{owner}/{repo}/git/commits
   { "message": "...", "tree": "<new tree>", "parents": ["<head sha>"] }
   → { "sha": "<commit>", "verification": { "verified": true, "reason": "valid", ... } }

3. PATCH /repos/{owner}/{repo}/git/refs/heads/{branch}
   { "sha": "<commit>", "force": false }
   → { "ref": "refs/heads/...", "object": { "sha": "<commit>" } }
```

`verification.verified` in step 2 is checked **before** step 3 runs, so an unverified commit never lands on the branch. Afterward, `kirasync-bot` re-reads `GET /repos/{owner}/{repo}/commits/{sha}` to confirm the remote record as well.

### Important edge cases

| Case | Behavior |
| --- | --- |
| **Rebase and merge** | GitHub recreates commits without signing them, so the Verified badge is lost. Merge commits and squash merges created by GitHub stay signed. |
| **Branch protection** | Rules requiring signed commits accept `kirasync-bot` commits because they carry a real GitHub signature. |
| **Empty commits** | Refused with `EmptyCommitError` when the resulting tree SHA matches the base tree. |
| **Concurrent writes** | Ref updates use `force: false`. On `409`/`422`, the commit is rebuilt on the new head up to 3 attempts before raising `CommitConflictError`. Pass `--expected-head` to fail immediately on race conditions. |
| **Rate limits** | Each commit makes ~5–6 REST calls; installation tokens are cached for their lifetime. Pass `KIRASYNC_IDENTITY_TOKEN` in CI to avoid the unauthenticated `GET /users/{login}` limit. |
| **Empty repositories** | Not bootstrapped automatically. Create an initial commit first (for example, a README) before running the bot. |

### Official references

- [Signature verification for bots](https://docs.github.com/en/authentication/managing-commit-signature-verification/about-commit-signature-verification#signature-verification-for-bots)
- [REST API: Create a commit](https://docs.github.com/en/rest/git/commits#create-a-commit) &middot; [Create a tree](https://docs.github.com/en/rest/git/trees#create-a-tree) &middot; [Update a reference](https://docs.github.com/en/rest/git/refs#update-a-reference)
- [Generate a JWT for a GitHub App](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-json-web-token-jwt-for-a-github-app)
- [Authenticate as an installation](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation)
- [GitHub Blog: Commit signing support for bots and GitHub Apps](https://github.blog/engineering/platform-security/commit-signing-support-for-bots-and-other-github-apps/)

---

## GitHub App Setup

One-time setup in the GitHub UI (~5 minutes). Once configured, every workflow and repository reuses the same App.

!!! tip "Two common pitfalls"
    - Use the numeric **App ID**, **not** the Client ID (`Iv1.…`).
    - **Creating** and **installing** the App are separate steps. Requests fail with `InstallationNotFoundError` until the App is installed.

### 1. Create the App

Open **Settings → Developer settings → GitHub Apps → New GitHub App**:

| Field | Value |
| --- | --- |
| **GitHub App name** | e.g. `kirasync2748` (determines bot login: `kirasync2748[bot]`) |
| **Description** | Personal automation bot |
| **Homepage URL** | `https://github.com/kirasync2748` |
| **Webhook → Active** | Leave **unchecked** (no inbound endpoint needed) |
| **Where can this App be installed?** | **Only on this account** (recommended for personal automation) |

Under **Repository permissions**, grant only:

| Permission | Access |
| --- | --- |
| **Contents** | Read and write |
| **Metadata** | Read-only |

Leave every other permission at **No access**, and subscribe to **no webhook events**. Click **Create GitHub App**.

!!! note "Private vs. public repository & App visibility"
    - Making this **repository** public requires **no code changes**. It lets workflows check out the toolkit without a `TOOLKIT_READ_TOKEN` secret and enables free GitHub Pages hosting.
    - Making the **GitHub App** public (*Any account*) also requires **no code changes** — your private key stays secret with you. However, other users would be able to install your App on their accounts (showing up as unused entries in `installations`), so keep the App set to **Only on this account** unless you intend to share installations.

### 2. Generate credentials

1. Copy the numeric **App ID** shown on the App settings page.
2. Click **Private keys → Generate a private key** to download the `.pem` file.
3. Keep the file outside version control (`.gitignore` already excludes `*.pem`).

Up to **25 keys** can be active simultaneously for zero-downtime rotation.

### 3. Install the App

1. Open **Install App** on the App page.
2. Click **Install** next to your account (`kirasync2748`).
3. Choose **All repositories** (recommended so future repos work automatically) or **Only select repositories**.

### 4. Store the Actions secrets

In **Settings → Secrets and variables → Actions → New repository secret**, add:

| Secret | Value |
| --- | --- |
| `KIRASYNC_APP_ID` | Numeric App ID |
| `KIRASYNC_PRIVATE_KEY` | Entire `.pem` file contents, including `BEGIN` and `END` lines |

| Where the workflow runs | Where to store the secrets |
| --- | --- |
| Central runner repo (`kirasync2748/kirasync2748-bot`), targeting other repos | Central repo only |
| Directly inside each repository on its own schedule | Each repository that runs the workflow |

Never commit private keys to files, workflow YAML, issues, or chat messages.

### 5. Verify with `doctor` and a smoke test

```bash
export KIRASYNC_APP_ID=123456
export KIRASYNC_PRIVATE_KEY_FILE=/secure/path/to/app.private-key.pem

kirasync-bot doctor
```

Example output:

```json
{
  "app": { "id": 123456, "slug": "kirasync2748", "name": "kirasync2748", "owner": "kirasync2748", "html_url": "https://github.com/apps/kirasync2748" },
  "bot": {
    "login": "kirasync2748[bot]",
    "user_id": 987654321,
    "email": "987654321+kirasync2748[bot]@users.noreply.github.com"
  },
  "required_repository_permissions": { "contents": "write", "metadata": "read" },
  "installations": [
    { "id": 42, "account": "kirasync2748", "repository_selection": "all", "suspended": false }
  ],
  "warnings": []
}
```

Then run a quick commit + verify test on a scratch branch:

```bash
kirasync-bot commit \
  --repo kirasync2748/<repo> \
  --branch bot-smoke-test \
  --message "chore: verify bot signing" \
  --set "bot-smoke-test.txt=hello"

kirasync-bot verify --repo kirasync2748/<repo> --sha <sha> --require-bot
```

Confirm `"verified": true` and `"matches_bot": true`, inspect the **Verified** badge on GitHub, and delete the test branch.

### Key rotation & emergency revocation

1. Generate a new private key on the App page.
2. Update `KIRASYNC_PRIVATE_KEY` in every repository that holds it.
3. Run `kirasync-bot doctor` to verify the new key works.
4. Delete the old private key on the App page.

For an immediate stop, **suspend the installation** or delete the App. New token issuance stops immediately and existing tokens expire within 1 hour.

---

## Environment Variables

| Variable | Required | Default | Purpose |
| --- | :---: | --- | --- |
| `KIRASYNC_APP_ID` | Yes | — | Numeric GitHub App ID |
| `KIRASYNC_PRIVATE_KEY` | One of two | — | PEM private key (real newlines or escaped `\n`) |
| `KIRASYNC_PRIVATE_KEY_FILE` | One of two | — | Path to a local `.pem` private key file |
| `KIRASYNC_APP_SLUG` | No | `GET /app` | Skip the `/app` lookup when resolving `<slug>[bot]` |
| `KIRASYNC_IDENTITY_TOKEN` | No | None | Optional short-lived token (set to `${{ github.token }}` in Actions) for authenticated `GET /users/{slug}[bot]` lookup |
| `GITHUB_API_URL` | No | `https://api.github.com` | Base API URL (for GitHub Enterprise Server) |

---

## Command Line Reference

`kirasync-bot` writes structured JSON to `stdout` and audit logs/errors to `stderr`.

=== "`doctor`"

    Checks credentials, fetches `GET /app`, resolves the bot account, and lists installations.

    ```bash
    kirasync-bot doctor
    kirasync-bot doctor --strict   # Exit 1 if warnings is non-empty
    ```

    Returns: `app`, `bot`, `required_repository_permissions`, `installations`, and `warnings`.

=== "`installations`"

    Lists every installation associated with the App.

    ```bash
    kirasync-bot installations
    ```

    Returns: `{"installations": [...]}`.

=== "`repos`"

    Lists repositories accessible to a given installation (`full_name`, `default_branch`, `private`, `archived`, `can_push`).

    ```bash
    kirasync-bot repos --installation-id 42
    ```

=== "`commit`"

    Creates a single atomic, verified bot commit on a repository branch.

    ```bash
    kirasync-bot commit \
      --repo owner/repo \
      --branch automation/update \
      --message "chore: refresh report" \
      --set "report.txt=content" \
      --set-file "assets/data.json=./data.json" \
      --delete "assets/old.json"
    ```

    | Flag | Required | Description |
    | --- | :---: | --- |
    | `--repo` | Yes | Target repository as `owner/name` |
    | `--branch` | Yes | Target branch (created from base branch if missing) |
    | `--message` | Yes | Non-empty commit message |
    | `--set` | 1+ change | Inline file write `PATH=CONTENT` (first `=` splits; repeatable) |
    | `--set-file` | 1+ change | Local file `PATH=LOCAL_FILE` (UTF-8 inline, binary as base64 blob; repeatable) |
    | `--delete` | 1+ change | Delete `PATH` (repeatable) |
    | `--base-branch` | No | Branch to fork from when creating a new target branch |
    | `--expected-head` | No | Fail immediately if the branch head SHA differs |
    | `--installation-id` | No | Skip discovery and use this installation ID |

    Returns: `repository`, `branch`, `sha`, `tree_sha`, `verified`, `verification_reason`, `author`, `author_email`, `created_branch`, and `attempts`.

=== "`verify`"

    Reads a commit back from GitHub and reports its verification and attribution status.

    ```bash
    kirasync-bot verify --repo owner/repo --sha <sha>
    kirasync-bot verify --repo owner/repo --sha <sha> --require-bot
    ```

    Returns: `repository`, `sha`, `verified`, `verification_reason`, `signature_type`, `author`, `author_email`, `attributed_to`, and `matches_bot`.

    Exits with `3` if `verified` is `false`, or (with `--require-bot`) if the commit does not belong to this App's bot account.

=== "`--version`"

    ```bash
    kirasync-bot --version
    ```

### Exit codes

| Code | Meaning |
| :---: | --- |
| `0` | Success |
| `1` | Unexpected error, invalid arguments, I/O error, or warnings under `doctor --strict` |
| `2` | Configuration error (missing/invalid App ID or private key) |
| `3` | GitHub did not verify the commit or attribution did not match the bot |

---

## Python SDK

Use `GitHubApp.from_env()` as a context manager to commit text files, binary assets, or deletions:

```python
from kirasync_bot import EmptyCommitError, FileChange, GitHubApp

with GitHubApp.from_env() as app:
    try:
        result = app.commit(
            repository="owner/repo",
            branch="automation/update",
            message="chore: refresh generated assets",
            changes=[
                FileChange.write("status.txt", "ok\n"),
                FileChange.from_path("public/logo.png", "./logo.png"),
                FileChange.delete("obsolete.txt"),
            ],
        )
        print(result.sha, result.verified, result.author_login)
    except EmptyCommitError:
        print("Remote branch already has identical content.")
```

### `FileChange` helpers

| Helper | Purpose |
| --- | --- |
| `FileChange.write(path, content, mode="100644")` | Write a UTF-8 text file inline in the tree |
| `FileChange.write_bytes(path, data, mode="100644")` | Write raw bytes uploaded as a base64 blob |
| `FileChange.from_path(path, local_path)` | Auto-detect UTF-8 text vs. binary from a local file |
| `FileChange.delete(path)` | Delete a file from the tree (`sha: null`) |

See [`examples/commit_file.py`](https://github.com/kirasync2748/kirasync2748-bot/blob/main/examples/commit_file.py) and [`examples/multi_repository.py`](https://github.com/kirasync2748/kirasync2748-bot/blob/main/examples/multi_repository.py) for runnable examples.

---

## GitHub Actions Integration

=== "Reusable workflow"

    Call `.github/workflows/reusable-verified-commit.yml` from any repository where the App is installed:

    ```yaml
    name: Nightly status

    on:
      schedule:
        - cron: "0 3 * * *"
      workflow_dispatch:

    permissions:
      contents: read

    jobs:
      status:
        uses: kirasync2748/kirasync2748-bot/.github/workflows/reusable-verified-commit.yml@main
        with:
          repository: ${{ github.repository }}
          branch: automation/status
          message: "chore: update status"
          path: automation/status.txt
          content: "updated"
        secrets: inherit

      report:
        needs: status
        runs-on: ubuntu-24.04
        steps:
          - run: echo "Verified commit: ${{ needs.status.outputs.sha }}"
    ```

    | Input | Required | Default | Description |
    | --- | :---: | --- | --- |
    | `repository` | Yes | — | Target repository (`owner/name`) |
    | `branch` | Yes | — | Target branch (created if missing) |
    | `message` | Yes | — | Commit message |
    | `path` | Yes | — | File path relative to repository root |
    | `content` | No | UTC timestamp | File content |
    | `base_branch` | No | Default branch | Base branch when creating a new branch |
    | `toolkit_repository` | No | `kirasync2748/kirasync2748-bot` | Repository hosting this toolkit |
    | `toolkit_ref` | No | `main` | Git ref to install |

    | Secret | Required | Description |
    | --- | :---: | --- |
    | `KIRASYNC_APP_ID` | Yes | Numeric App ID |
    | `KIRASYNC_PRIVATE_KEY` | Yes | PEM private key |
    | `toolkit_token` | No | Read token for private toolkit repos (defaults to `github.token`; unnecessary when public) |

    **Output:** `sha` — SHA of the verified commit.

    The workflow automatically passes `KIRASYNC_IDENTITY_TOKEN: ${{ github.token }}` and executes `kirasync-bot verify --require-bot` before finishing.

=== "Direct checkout (custom jobs)"

    For multi-file collectors or custom Python jobs, check out the toolkit, install it, and call the SDK or CLI directly:

    ```yaml
    - name: Checkout kirasync2748-bot toolkit
      uses: actions/checkout@v7
      with:
        repository: kirasync2748/kirasync2748-bot
        ref: main
        path: _kirasync_bot
        # Only needed while kirasync2748/kirasync2748-bot is private:
        # token: ${{ secrets.TOOLKIT_READ_TOKEN }}
        persist-credentials: false

    - name: Install kirasync-bot
      run: |
        python3 -m pip install ./_kirasync_bot
        rm -rf _kirasync_bot

    - name: Commit changes as bot
      env:
        KIRASYNC_APP_ID: ${{ secrets.KIRASYNC_APP_ID }}
        KIRASYNC_PRIVATE_KEY: ${{ secrets.KIRASYNC_PRIVATE_KEY }}
        KIRASYNC_IDENTITY_TOKEN: ${{ github.token }}
      run: |
        kirasync-bot commit \
          --repo "${{ github.repository }}" \
          --branch "${{ github.ref_name }}" \
          --message "chore: automated refresh" \
          --set-file "data/output.json=./data/output.json"
    ```

    Passing `KIRASYNC_IDENTITY_TOKEN: ${{ github.token }}` is recommended on public runners to avoid hitting GitHub's low unauthenticated rate limit when resolving `<slug>[bot]`.

=== "Test inside this repo"

    `.github/workflows/example-verified-commit.yml` calls the reusable workflow against the current commit. Trigger it manually from:

    **Actions → Bot - verified commit → Run workflow**

    It defaults to this repository and accepts any other installed repository in its `repository` input.

---

## Security & Audit Logging

`kirasync-bot` is designed with least privilege and zero secret persistence. Full details live in [`SECURITY.md`](https://github.com/kirasync2748/kirasync2748-bot/blob/main/SECURITY.md).

- **Secrets stay in memory** — read from environment variables, redacted in `__repr__` and `__str__`.
- **Sink-level redaction** — audit logs scrub `gh[pousr]_…`, `github_pat_…`, PEM blocks, JWTs, and sensitive field names (`token`, `private_key`, `authorization`, etc.).
- **Path & ref validation** — rejects path traversal (`..`), `.git` segments, backslashes, absolute paths, and malformed branch names.
- **No inbound surface** — webhooks are off; nothing listens on any port.

Every major event emits one JSON line on `stderr`:

```json
{"action":"commit.created","app_id":123456,"attempt":1,"author":"kirasync2748[bot]","branch":"main","created_branch":false,"installation_id":42,"level":"info","parent":"9a1b…","repository":"kirasync2748/demo","sha":"4f2c…","tree":"7e8d…","ts":"2026-12-01T08:27:00+00:00","verified":true}
```

---

## Troubleshooting

| Error / Symptom | Cause | Fix |
| --- | --- | --- |
| `KIRASYNC_APP_ID is not set` | Secret wasn't forwarded into step `env:` | Add `KIRASYNC_APP_ID` and `KIRASYNC_PRIVATE_KEY` to `env:` |
| `KIRASYNC_APP_ID must be numeric` | Client ID (`Iv1.…`) was used instead of App ID | Copy the numeric App ID from the App settings page |
| `does not contain a PEM-encoded private key` | Key truncated or malformed | Paste the entire `.pem` including `BEGIN` and `END` lines |
| `401 Bad credentials` on `/app` | Wrong or revoked private key | Generate a fresh key and update the secret |
| `The App is not installed on owner/repo` | App missing on repo or outside selected list | Install on **All repositories** or add the repo |
| `Installation … is suspended` | Installation was paused | Reactivate under **Installed GitHub Apps** |
| `has 'read' access to repository contents` | Missing write permission | Set **Contents: Read and write**, then re-approve installation |
| `403 API rate limit exceeded` on `/users/…` | Unauthenticated bot-user lookup limit hit | Pass `KIRASYNC_IDENTITY_TOKEN: ${{ github.token }}` |
| `Update is not a fast forward` | Branch moved mid-commit | Retried automatically (up to 3 attempts) |
| `UnverifiedCommitError` | GitHub refused to sign the commit | Confirm no custom author/committer/signature is sent |
| `Resource not accessible by integration` | Scoped token lacks needed permission | Check installation permissions and re-approve |

---

## Development

Run the exact checks executed in CI (`ruff`, `mypy --strict`, `pytest` ≥ 90% coverage, `pip-audit --strict`, and `mkdocs build --strict`):

```bash
./scripts/check.sh        # Linux and macOS
./scripts/check.ps1       # Windows PowerShell
```

Preview this documentation site locally:

```bash
python -m pip install -e ".[docs]"
mkdocs serve
```
