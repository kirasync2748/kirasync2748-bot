---
title: Cookbook — How It's Built, Forking & Recipes
hide:
  - navigation
---

<div class="kb-hero" markdown>
<img class="kb-hero-avatar" src="../assets/kirasync-bot.png" alt="kirasync-bot" />
<div class="kb-eyebrow">Engineering Cookbook &middot; Origin Story &middot; Fork Guide &middot; Recipes</div>

# The `kirasync-bot` Cookbook

<p class="kb-subtitle">
  How this toolkit was designed and built, <strong>why</strong> every decision exists,
  how to <strong>fork it for your own GitHub account</strong> in minutes, and ready-to-use
  automation recipes you can copy straight into any repository.
</p>

<div class="kb-actions">
  <a class="kb-btn kb-btn-primary" href="#part-2-fork-use-it-on-your-own-account">Fork for Your Account</a>
  <a class="kb-btn kb-btn-secondary" href="#part-3-real-world-recipes">Browse Recipes</a>
  <a class="kb-btn kb-btn-ghost" href="../">&larr; Back to Docs</a>
</div>

<div class="kb-stats">
  <div class="kb-stat">
    <span class="kb-stat-value">11 modules</span>
    <span class="kb-stat-label">Clean, typed architecture</span>
  </div>
  <div class="kb-stat">
    <span class="kb-stat-value">~5 min</span>
    <span class="kb-stat-label">Fork to first verified commit</span>
  </div>
  <div class="kb-stat">
    <span class="kb-stat-value">8 recipes</span>
    <span class="kb-stat-label">Copy-paste workflows &amp; SDK</span>
  </div>
  <div class="kb-stat">
    <span class="kb-stat-value">100%</span>
    <span class="kb-stat-label">Dynamic identity lookup</span>
  </div>
</div>
</div>

---

## Part 1 — How It Was Made & Why

### Why this project exists

Every developer who automates repositories eventually hits the same wall:

1. **Personal Access Tokens (PATs) are a liability.** They impersonate your personal account, often carry broader permissions than needed, expire at the worst time, and tie automation to one person.
2. **Default `GITHUB_TOKEN` commits feel second-class or trigger quirks.** Actions pushes attributed to `github-actions[bot]` aren't cryptographically signed with your own App identity, and they can't commit across repositories.
3. **`git push` with a GitHub App installation token creates *Unverified* commits.** Even with a valid App token, GitHub only signs commits created through the REST API — and bot users cannot register GPG keys.
4. **Setting `author` or `committer` breaks signing.** It's the #1 trap: passing `"author": {"name": "my-app[bot]", ...}` looks clean, yet GitHub silently refuses to sign the commit if custom author, committer, or signature fields are present.

`kirasync-bot` was built once to solve all four problems permanently — a small, strict, zero-subprocess Python toolkit that any workflow can reuse to produce **real GitHub-signed `Verified` commits** with minimum permissions.

### Architecture blueprint (how the code fits together)

Each module in `src/kirasync_bot/` owns one narrow job, making the codebase easy to read, audit, and extend:

```mermaid
flowchart TB
    CLI["cli.py<br/>CLI &amp; exit codes (0/1/2/3)"] --> APP["app.py<br/>GitHubApp facade"]
    SDK["Python SDK / Workflows"] --> APP
    APP --> CFG["config.py<br/>Env parsing &amp; least-privilege spec"]
    APP --> AUTH["auth.py<br/>RS256 JWT + scoped token cache"]
    APP --> ID["identity.py<br/>Dynamic &lt;slug&gt;[bot] resolution"]
    APP --> INST["installations.py<br/>Discovery &amp; suspension guards"]
    APP --> REPO["repositories.py<br/>Write-access &amp; archive checks"]
    APP --> COM["commits.py<br/>Tree &rarr; Commit &rarr; Verify &rarr; Ref"]
    AUTH --> HTTP["client.py<br/>Minimal httpx wrapper + retries"]
    ID --> HTTP
    INST --> HTTP
    REPO --> HTTP
    COM --> HTTP
    APP --> AUD["audit.py<br/>JSONL stderr + secret redaction"]
    HTTP --> ERR["errors.py<br/>Typed fail-closed exceptions"]
```

| Module | Job | Why it's designed this way |
| --- | --- | --- |
| `config.py` | Loads `KIRASYNC_*` env vars, normalizes PEM newlines, defines `REQUIRED_REPOSITORY_PERMISSIONS` | Single source of truth; credentials never touch disk and are redacted in `repr()` |
| `auth.py` | Signs 9-minute RS256 JWTs (`iat` backdated 60s), mints 1-hour installation tokens scoped to **1 repository** | Minimizes blast radius; cached in memory and auto-refreshed before expiry |
| `client.py` | Thin `httpx` wrapper with `X-GitHub-Api-Version`, `Retry-After` handling, origin-checked pagination, and 401 refresh | Never logs request headers; retries only idempotent `GET` calls |
| `identity.py` | Calls `GET /app` for the slug, then `GET /users/<slug>[bot]` for the numeric bot user ID | Dynamically works for **any** GitHub App — no hardcoded bot name or ID |
| `installations.py` | Paginates `/app/installations`, resolves installations per repo/user, blocks suspended ones | Fails loudly with actionable errors (`InstallationNotFoundError`, `InstallationSuspendedError`) |
| `repositories.py` | Verifies the repo isn't archived and the minted token actually has `contents: write` | Checks token permissions directly rather than relying on `permissions.push` |
| `commits.py` | Deduplicates paths, uploads binary blobs, builds trees, creates unsigned-payload commits, checks `verification.verified` *before* moving the ref, confirms remotely | Never sends `author`, `committer`, or `signature`; never forces refs (`force: false`) |
| `audit.py` | Emits one sorted JSON line per event to `stderr` with regex + key-name scrubbing | Makes CI logs searchable without ever leaking tokens, JWTs, or PEM blocks |
| `errors.py` | Shared `KirasyncError` hierarchy (`ConfigurationError`, `UnverifiedCommitError`, `EmptyCommitError`, etc.) | Callers and CI exit codes react accurately to every failure mode |
| `app.py` | Wires everything into `GitHubApp` + `doctor()` self-check | One ergonomic entry point for both Python scripts and the CLI |
| `cli.py` | Exposes `doctor`, `installations`, `repos`, `commit`, and `verify` | Clean JSON on `stdout`, errors/audit on `stderr`, meaningful exit codes |

### Key engineering lessons baked in

These are real pitfalls discovered and fixed while building `kirasync-bot`:

1. **Check the minted token's `contents: write` permission — not `repository.permissions.push`.**
   GitHub sometimes returns `permissions.push: false` (or omits it) on repository payloads when authenticating with an installation access token, even when the App has write access. Checking `token.permissions["contents"] == "write"` is reliable.
2. **Accept GitHub's signing committer identity.**
   When GitHub signs a bot commit created through the Git Database API, it sets `author` to `<slug>[bot]` and `committer` to `GitHub <noreply@github.com>` (`web-flow`). Your verification logic must allow `web-flow` as `committer` while still requiring `<slug>[bot]` as `author`.
3. **Never send an App JWT to `GET /users/{login}`.**
   GitHub accepts App JWTs on `GET /app`, but rejects them on `GET /users/{login}`. `kirasync-bot` uses a separate client for the user lookup and accepts an optional short-lived `KIRASYNC_IDENTITY_TOKEN` (set to `${{ github.token }}` in Actions) to avoid GitHub's 60 req/hr unauthenticated limit on shared runners.
4. **Refuse empty commits cleanly.**
   If `new_tree_sha == base_tree_sha`, don't create a pointless empty commit — raise `EmptyCommitError` so scheduled jobs can exit cleanly with zero noise.
5. **Test against a fake GitHub API that enforces the signing rule.**
   The test suite (`tests/fake_github.py`) literally marks a commit unverified if a request includes `author`, `committer`, or `signature`. A regression that introduces an unsigned path fails CI immediately.
6. **Pin everything and automate hygiene.**
   Exact dependency versions in `pyproject.toml`, weekly Dependabot PRs, `ruff` lint/format, `mypy --strict`, `pytest --cov-fail-under=90`, `pip-audit --strict`, `actionlint`, and `mkdocs build --strict` keep the toolkit rock-solid.

---

## Part 2 — Fork & Use It on Your Own Account

Want your own verified bot (`your-bot-name[bot]`) with full ownership? You don't have to rewrite a single line of Python logic!

### Do you even need to fork?

| Your goal | Fork needed? | Why |
| --- | :---: | --- |
| Call the reusable workflow or install `kirasync-bot` using **your own** GitHub App ID & key | **No** | Every runtime setting comes from your secrets (`KIRASYNC_APP_ID`, `KIRASYNC_PRIVATE_KEY`) — identity is looked up dynamically |
| Own your own copy, pin custom defaults, customize docs/branding, or freeze versions | **Yes** | Full control over your fork's workflows, docs site, releases, and code |

### Step-by-step fork guide

#### Step 1 — Fork the repository

Click **Fork** on [`kirasync2748/kirasync2748-bot`](https://github.com/kirasync2748/kirasync2748-bot) (or use the CLI):

```bash
gh repo fork kirasync2748/kirasync2748-bot --clone
cd kirasync2748-bot
```

#### Step 2 — Create *your own* GitHub App

Go to **GitHub → Settings → Developer settings → GitHub Apps → New GitHub App**:

| Field | Recommended value |
| --- | --- |
| **GitHub App name** | `<your-bot-slug>` (becomes `<your-bot-slug>[bot]`) |
| **Homepage URL** | `https://github.com/<your-username>/<your-fork-name>` |
| **Webhook → Active** | **Unchecked** |
| **Where can this App be installed?** | **Only on this account** |
| **Repository permissions → Contents** | **Read and write** |
| **Repository permissions → Metadata** | **Read-only** |
| **Everything else** | No access / no events |

Click **Create GitHub App**, copy the numeric **App ID**, and click **Generate a private key** to save the `.pem` file somewhere safe outside the repo.

#### Step 3 — Install your App on your account

On your App's page: **Install App → Install** next to your username (or org) → choose **All repositories** (or select specific repos).

#### Step 4 — Add your Actions secrets

In your fork (and any other repo running its own workflow): **Settings → Secrets and variables → Actions → New repository secret**:

- `KIRASYNC_APP_ID` → your numeric App ID
- `KIRASYNC_PRIVATE_KEY` → full contents of your `.pem` file (including `BEGIN`/`END` lines)

#### Step 5 — Customize branding & defaults (optional)

No Python logic needs changing — update these only if you want your fork's URLs, docs, and defaults to point at your account:

| File | What to update |
| --- | --- |
| `.github/workflows/reusable-verified-commit.yml` | Default `toolkit_repository` value and comment label `kirasync2748[bot]` |
| `mkdocs.yml` | `site_url`, `repo_url`, `repo_name`, and `Security` link |
| `pyproject.toml` | `[project.urls]` and `authors` (and package name if publishing to PyPI) |
| `src/kirasync_bot/client.py` | `USER_AGENT` string (optional) |
| `src/kirasync_bot/cli.py` | Help `description` string (optional) |
| `README.md` & `docs/` | Badges, repo URLs, and example account names |
| `tests/test_repository_hygiene.py` | Update `CANONICAL_REPOSITORY` if you run the test suite after renaming |

#### Step 6 — Enable your own Docs site (optional)

In your fork, open **Settings → Pages → Build and deployment → Source: GitHub Actions**. Push a change to `docs/` (or run **Actions → Docs → Run workflow**), and your docs go live at:

```text
https://<your-username>.github.io/<your-fork-name>/
```

#### Step 7 — Run `doctor` and your first verified commit

```bash
python -m pip install .

export KIRASYNC_APP_ID=<your-app-id>
export KIRASYNC_PRIVATE_KEY_FILE=/path/to/your-app.private-key.pem

kirasync-bot doctor --strict
```

Then test it via GitHub Actions: open **Actions → Bot - verified commit → Run workflow** inside your fork, and inspect the resulting commit on GitHub to see the green **Verified** badge attributed to `<your-bot-slug>[bot]`.

---

## Part 3 — Real-World Recipes

### Recipe 1: Daily automated file update (Reusable Workflow)

The simplest pattern — zero Python code required:

```yaml
name: Daily Status

on:
  schedule:
    - cron: "0 3 * * *"
  workflow_dispatch:

permissions:
  contents: read

jobs:
  update:
    uses: <your-owner>/<your-fork>/.github/workflows/reusable-verified-commit.yml@main
    with:
      repository: ${{ github.repository }}
      branch: automation/status
      message: "chore: daily heartbeat"
      path: status.txt
      content: "ok"
    secrets: inherit
```

!!! tip "Calling a private fork"
    If your toolkit fork is **private**, pass `toolkit_token: ${{ secrets.TOOLKIT_READ_TOKEN }}` under `secrets:` instead of relying on `github.token`. Once the fork is **public**, `toolkit_token` isn't needed at all.

---

### Recipe 2: Multi-file collector with binary assets & deletions

This is the exact pattern used in production collectors (such as `kiraiptv`): run your scripts, inspect modified/untracked/deleted/renamed files with `git status --porcelain=v1 -z`, commit them atomically in one verified bot commit, gracefully ignore unchanged runs, and double-check the signature:

```yaml
- name: Checkout bot toolkit
  uses: actions/checkout@v7
  with:
    repository: kirasync2748/kirasync2748-bot
    ref: main
    path: _kirasync_bot
    # Only needed if the toolkit repo is private:
    # token: ${{ secrets.TOOLKIT_READ_TOKEN }}
    persist-credentials: false

- name: Install kirasync-bot
  run: |
    python3 -m pip install ./_kirasync_bot
    rm -rf _kirasync_bot

- name: Commit refreshed files as bot
  id: bot_commit
  env:
    KIRASYNC_APP_ID: ${{ secrets.KIRASYNC_APP_ID }}
    KIRASYNC_PRIVATE_KEY: ${{ secrets.KIRASYNC_PRIVATE_KEY }}
    KIRASYNC_IDENTITY_TOKEN: ${{ github.token }}
    GITHUB_REPOSITORY: ${{ github.repository }}
    TARGET_BRANCH: ${{ github.ref_name }}
  run: |
    set -euo pipefail
    python3 - <<'PY'
    import json, os, subprocess
    from kirasync_bot import EmptyCommitError, FileChange, GitHubApp

    # Limit to the directories your collector owns
    raw = subprocess.check_output(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", "data", "public/assets"]
    )
    if not raw:
        print("No updates detected.")
        raise SystemExit(0)

    tokens = [t.decode("utf-8") for t in raw.split(b"\0") if t]
    changes: list[FileChange] = []
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        status, path = entry[:2], entry[3:]
        if "R" in status or "C" in status:
            old_path = tokens[i + 1]
            changes.append(FileChange.from_path(path, path))
            if "R" in status:
                changes.append(FileChange.delete(old_path))
            i += 2
        elif "D" in status:
            changes.append(FileChange.delete(path))
            i += 1
        else:
            changes.append(FileChange.from_path(path, path))
            i += 1

    with GitHubApp.from_env() as app:
        try:
            result = app.commit(
                repository=os.environ["GITHUB_REPOSITORY"],
                branch=os.environ["TARGET_BRANCH"],
                message="chore: refresh generated data & assets",
                changes=changes,
            )
        except EmptyCommitError:
            print("Remote branch already matches local output.")
            raise SystemExit(0)

        print(json.dumps(result.as_dict(), indent=2, sort_keys=True))
        if not result.verified:
            raise SystemExit(3)

        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write(f"sha={result.sha}\n")
    PY

- name: Verify bot commit signature
  if: steps.bot_commit.outputs.sha != ''
  env:
    KIRASYNC_APP_ID: ${{ secrets.KIRASYNC_APP_ID }}
    KIRASYNC_PRIVATE_KEY: ${{ secrets.KIRASYNC_PRIVATE_KEY }}
    KIRASYNC_IDENTITY_TOKEN: ${{ github.token }}
  run: |
    kirasync-bot verify \
      --repo "${{ github.repository }}" \
      --sha "${{ steps.bot_commit.outputs.sha }}" \
      --require-bot
```

Notice `FileChange.from_path()` automatically handles **both** UTF-8 text files (inline in the tree) and binary files like PNGs/WebPs (uploaded as deduplicated base64 blobs).

---

### Recipe 3: Branch-first commits (protect `main`)

Prefer reviewing bot updates via Pull Request instead of committing straight to `main`? Commit to an automation branch (created from `main` automatically if it doesn't exist):

```bash
kirasync-bot commit \
  --repo owner/repo \
  --branch automation/nightly \
  --base-branch main \
  --message "chore: nightly data refresh" \
  --set-file "data/latest.json=./data/latest.json"
```

Because `kirasync-bot` commits carry a real GitHub signature, branch protection rules that require **signed commits** accept them cleanly. Just avoid **Rebase and merge** on GitHub, since rebasing rewrites commits without the bot signature — use **Merge commit** or **Squash and merge** instead.

---

### Recipe 4: Multi-repository sweep

Update every writable, non-archived repository covered by an installation — each repository gets its own scoped installation token so one failure never stops the rest:

```python
from kirasync_bot import EmptyCommitError, FileChange, GitHubApp, KirasyncError

with GitHubApp.from_env() as app:
    for repo in app.repositories.list(installation_id=42):
        if repo.archived:
            continue
        try:
            result = app.commit(
                repository=repo.full_name,
                branch=repo.default_branch,
                message="chore: sync policy file",
                changes=[FileChange.from_path("POLICY.txt", "./POLICY.txt")],
            )
            print(f"OK   {result.full_name} {result.sha[:8]} verified={result.verified}")
        except EmptyCommitError:
            print(f"SKIP {repo.full_name} (already up to date)")
        except KirasyncError as exc:
            print(f"FAIL {repo.full_name}: {exc}")
```

!!! note "Permission check tip"
    Always catch `RepositoryAccessError` / `KirasyncError` rather than trusting `repo.can_push` blindly on installation tokens, since GitHub can omit `permissions.push` on some installation responses even when `contents: write` is granted.

---

### Recipe 5: Prevent overwriting concurrent changes (`--expected-head`)

If a commit should abort immediately whenever someone else pushed to the branch after your job started:

```bash
HEAD_SHA="$(git rev-parse HEAD)"

kirasync-bot commit \
  --repo owner/repo \
  --branch main \
  --expected-head "${HEAD_SHA}" \
  --message "chore: apply generated index" \
  --set-file "index.json=./index.json"
```

`--expected-head` is checked **before** uploading any blobs, so a stale run writes nothing to the repository.

---

### Recipe 6: Local scripting & cron jobs

Keep the `.pem` file outside your project with strict permissions (`chmod 600`):

```bash
mkdir -p ~/.config/kirasync && chmod 700 ~/.config/kirasync
mv ~/Downloads/my-app.private-key.pem ~/.config/kirasync/app.pem
chmod 600 ~/.config/kirasync/app.pem

export KIRASYNC_APP_ID=123456
export KIRASYNC_PRIVATE_KEY_FILE="$HOME/.config/kirasync/app.pem"

kirasync-bot doctor --strict
```

---

### Recipe 7: GitHub Enterprise Server (GHES)

Point `GITHUB_API_URL` at your Enterprise instance's REST API endpoint:

```bash
export GITHUB_API_URL="https://github.company.example/api/v3"
kirasync-bot doctor
```

---

### Recipe 8: Supply-chain hardening (pin by commit SHA)

In sensitive production repositories, pin your toolkit checkout or reusable workflow to a full commit SHA instead of `@main`:

```yaml
uses: kirasync2748/kirasync2748-bot/.github/workflows/reusable-verified-commit.yml@4fd69f06... # main
```

---

## Part 4 — Operations & Maintenance

### Inspect audit logs with `jq`

`kirasync-bot` writes structured JSON lines to `stderr` while keeping command output clean on `stdout`. Split them to inspect audit events cleanly:

```bash
# Save audit trail to a file and pretty-print the commit result
kirasync-bot commit ... 2>>audit.jsonl | jq .

# Show every verified commit in the log
jq -c 'select(.action == "commit.created") | {ts, repository, branch, sha, verified}' audit.jsonl

# Check if any retries or errors happened
jq -c 'select(.level != "info")' audit.jsonl
```

### Zero-downtime private key rotation

GitHub allows up to **25 active private keys** per App:

1. **Generate** a new private key on your App's settings page.
2. **Update** `KIRASYNC_PRIVATE_KEY` in every repository running workflows.
3. **Verify** with `kirasync-bot doctor --strict` (or trigger a workflow run).
4. **Delete** the old private key on GitHub.

To stop everything **instantly**, suspend the installation — token minting stops immediately, and active tokens expire within 1 hour.

### Keep your fork synced with upstream

```bash
git remote add upstream https://github.com/kirasync2748/kirasync2748-bot.git
git fetch upstream
git checkout main
git merge upstream/main   # or git rebase upstream/main
git push origin main
```

### Checklist: Building your own GitHub App toolkit

If you're using `kirasync-bot` as a blueprint to build a **different** GitHub App bot (PR reviewer, labeler, release manager, etc.):

- [ ] **Start with least privilege** — request only the exact permissions you need and encode them in one constant checked by tests.
- [ ] **Short-lived JWTs & scoped tokens** — backdate `iat` by 60s, cap `exp` at 9 minutes, scope installation tokens to the single repository being touched.
- [ ] **Never log headers or raw secrets** — add a `redact()` sink and redact secrets inside `__repr__` / `__str__`.
- [ ] **Handle pagination & rate limits** — follow `Link: rel="next"` safely (same-origin only) and honor `Retry-After` on `429`.
- [ ] **Fail closed** — never fall back silently to an insecure or unsigned path when GitHub returns unexpected data.
- [ ] **Build an in-memory API fake** — mirror GitHub's real edge cases (signing rules, `409`/`422` conflicts, `401` token expiry, suspended installations) so CI runs fast and offline.
- [ ] **Ship `doctor` first** — a self-check CLI command eliminates 90% of setup debugging.
- [ ] **Enforce hygiene in CI** — `ruff`, `mypy --strict`, coverage floor, `pip-audit`, `actionlint`, and strict docs builds.

---

<div align="center">
  Ready to go back to the full API &amp; CLI reference? <a href="../"><strong>Return to Documentation &rarr;</strong></a>
</div>
