# Security policy

## Supported versions

The latest release on `main` is supported. This is a single-owner automation
toolkit, and older tags are not patched.

## Reporting a vulnerability

Please do not open a public issue for a security problem.

- Preferred: open a private advisory through **Security → Advisories → New
  draft security advisory** on this repository.
- Alternative: contact `kirasync2748` through GitHub.

Include the affected module, a minimal example that triggers the issue, and the
impact you believe it has. I aim to reply within seven days.

If a credential has been exposed, treat it as compromised. Revoke the private key
on the App page and rotate it using the steps below before doing anything else.

---

## Credential model

| Secret | Format | Lifetime | Where it lives | Exposure |
| --- | --- | --- | --- | --- |
| `KIRASYNC_APP_ID` | numeric | permanent | Actions secret or environment | Not sensitive on its own |
| `KIRASYNC_PRIVATE_KEY` | PEM (RSA) | until revoked | Actions secret or environment | Root credential; it can mint tokens for every installation |
| App JWT | RS256 | 9 minutes | memory only | Short-lived, never persisted |
| Installation access token | `ghs_…` | 1 hour | memory only | Cached per installation and scope, never logged |

There is no personal access token, OAuth token, client secret or long-lived
bearer token in this project. `rg "ghp_|GITHUB_TOKEN" src/` returns nothing, and
a test asserts that it stays that way.

## What the code does

- **Environment only.** Credentials are read from `KIRASYNC_APP_ID` and
  `KIRASYNC_PRIVATE_KEY`, or from the file named by
  `KIRASYNC_PRIVATE_KEY_FILE`. They are never written to disk.
- **No credential in `repr`.** `AppCredentials` and `InstallationToken` redact
  the secret in `__repr__` and `__str__`, so a log line or traceback cannot print
  it.
- **No header logging.** The HTTP client logs nothing. Audit records carry the
  method, path, status and request id only.
- **Redaction at the sink.** Every audit field passes through pattern scrubbing
  for `gh[pousr]_…`, `github_pat_…`, PEM blocks and JWTs. Field names such as
  `token`, `private_key` and `authorization` are replaced outright.
- **Short-lived, scoped tokens.** Installation tokens are minted per repository
  and cached only until just before they expire. A token minted for one
  repository cannot read another; the API enforces this, and a test covers it.
- **JWT hygiene.** `iat` is backdated by 60 seconds for clock drift, `exp` is 9
  minutes (GitHub's ceiling is 10), and the JWT is re-signed well before expiry.
- **No inbound surface.** Webhooks are inactive. The App exposes no endpoint.
- **Fail closed.** A commit that GitHub does not report as verified raises
  `UnverifiedCommitError`. There is no unsigned fallback and no `git push`.

## Least privilege

The App requests exactly:

- **Contents: Read and write**, required to create trees, commits and refs.
- **Metadata: Read-only**, required for every GitHub App.

No issues, pull requests, workflows, packages, administration, organization or
enterprise permissions are requested, and no webhook events are subscribed.

Tokens are narrowed at mint time to the single repository being written, so a
compromised token in a multi-repository run cannot reach the other repositories.

If an automation needs another permission, add it to the App and to
`REQUIRED_REPOSITORY_PERMISSIONS` in `src/kirasync_bot/config.py` so the change
is reviewed and visible in `kirasync-bot doctor`.

## Threat model

| Threat | Mitigation |
| --- | --- |
| Private key leaks | Short-lived tokens, per-repository scoping, audit trail, rotation, `*.pem` ignored by git |
| Stolen installation token | Expires within an hour, scoped to one repository, cannot change App permissions |
| Malicious repository content drives automation | Repository names and paths are validated; paths cannot escape (`..` and absolute paths are rejected); no shell execution and no subprocess |
| Concurrent writers corrupt a branch | Non-forced ref updates, rebuild and retry, optional `expected_head` guard |
| Silent downgrade to unsigned commits | `verification.verified` is checked before and after the ref moves; failure is fatal |
| Secrets in CI logs | Header-free logging plus sink-level redaction, asserted by tests |
| Supply-chain compromise | Exact version pins, Dependabot for pip and Actions, `pip-audit --strict` in CI, dependency review on pull requests |
| Webhook abuse | No webhook is configured |

### What the App can still do

Be explicit about the blast radius. Anyone holding the private key can act as the
App on every repository the App is installed on, within the granted permissions,
including writing to `main`. Protect `main` with branch protection if that
matters, and keep the installation scope as narrow as the automation allows.

## Key rotation

1. Generate a new private key on the App page. Up to 25 keys can be active at
   once.
2. Update `KIRASYNC_PRIVATE_KEY` in every consuming repository.
3. Run `kirasync-bot doctor` to confirm.
4. Delete the old key on the App page.

For an immediate stop, suspend the installation or delete the App. New tokens
stop immediately, and existing tokens expire within the hour.

## Dependency security

- Runtime dependencies are pinned to exact versions in `pyproject.toml`
  (`cryptography`, `httpx`, `PyJWT`).
- Development tools are pinned the same way.
- `.github/dependabot.yml` opens weekly update pull requests for pip and GitHub
  Actions.
- CI runs `pip-audit --strict .` and, on pull requests in public repositories,
  `actions/dependency-review-action` with `fail-on-severity: moderate`.
- CI also runs `ruff`, `mypy` in strict mode, `pytest` with a 90 percent coverage
  floor, a strict MkDocs build, a wheel build and `actionlint`.
- Workflows run with `permissions: contents: read` by default and use
  `persist-credentials: false` on checkout. Only the docs workflow requests
  `pages: write` and `id-token: write`, and only the dependency review job
  requests `pull-requests: read`.

## Audit logging

Every authentication, installation lookup, access check and commit emits one
JSON line to stderr:

```json
{"action":"commit.created","app_id":123456,"author":"kirasync2748[bot]","branch":"main","installation_id":42,"repository":"kirasync2748/demo","sha":"4f2c…","ts":"2026-12-01T08:27:00+00:00","verified":true}
```

Records never contain tokens, keys, JWTs, request bodies or file contents. The
log is the primary way to answer what the bot did and whether the commit was
verified.

## Operational checklist

- [ ] Webhooks inactive; no event subscriptions
- [ ] Only `Contents: Read and write` and `Metadata: Read-only` granted
- [ ] Installation scope is `all`, or a reviewed explicit list
- [ ] Both secrets stored as Actions secrets, never in files
- [ ] Branch protection on `main` requires pull requests or verified commits
- [ ] `kirasync-bot doctor` is green after every key rotation
- [ ] Dependabot alerts and `pip-audit` are clean
