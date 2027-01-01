"""In-memory fake of the GitHub REST endpoints this package uses.

The fake deliberately encodes GitHub's documented rule for verified bot
commits: a commit created through the Git Database API is signed by GitHub
*only* when the request is authenticated as the App and carries no ``author``,
``committer`` or ``signature``. If the implementation ever starts sending that
information, these tests fail.

It also enforces installation-token scoping, so a token minted for one
repository cannot read or write another.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import httpx

_NOREPLY = "users.noreply.github.com"


class FakeGitHub:
    def __init__(
        self,
        *,
        app_id: int = 123456,
        slug: str = "kirasync2748",
        bot_user_id: int = 987654321,
    ) -> None:
        self.app_id = app_id
        self.slug = slug
        self.bot_user_id = bot_user_id

        self.calls: list[dict[str, Any]] = []
        self.token_requests: list[dict[str, Any]] = []
        self.commit_requests: list[dict[str, Any]] = []
        self.tree_requests: list[dict[str, Any]] = []
        self.blob_requests: list[dict[str, Any]] = []
        self.ref_updates: list[dict[str, Any]] = []
        self.ref_creations: list[dict[str, Any]] = []

        self.installations: dict[int, dict[str, Any]] = {}
        self.repositories: dict[str, dict[str, Any]] = {}
        self.installation_repos: dict[int, list[str]] = {}
        self.tokens: dict[str, dict[str, Any]] = {}

        self.trees: dict[str, dict[str, tuple[str, str]]] = {}
        self.blobs: dict[str, bytes] = {}
        self.commits: dict[str, dict[str, Any]] = {}
        self.refs: dict[tuple[str, str], str] = {}

        # Failure injection knobs.
        self.sign_commits = True
        self.remote_verified: bool | None = None
        self.bot_author_override: tuple[str, str] | None = None
        self.conflicts_before_success = 0
        self.max_page_size = 100

        self._commit_counter = 0
        self._token_counter = 0

    # -- seeding -----------------------------------------------------------

    def add_installation(
        self,
        installation_id: int = 42,
        *,
        account: str = "kirasync2748",
        suspended: bool = False,
        selection: str = "all",
        contents_permission: str = "write",
    ) -> int:
        self.installations[installation_id] = {
            "id": installation_id,
            "account": {"login": account, "id": 1, "type": "User"},
            "target_type": "User",
            "repository_selection": selection,
            "permissions": {"contents": contents_permission, "metadata": "read"},
            "suspended_at": "2024-01-01T00:00:00Z" if suspended else None,
        }
        self.installation_repos.setdefault(installation_id, [])
        return installation_id

    def add_repository(
        self,
        full_name: str,
        *,
        installation_id: int = 42,
        default_branch: str = "main",
        push: bool = True,
        archived: bool = False,
        private: bool = True,
    ) -> str:
        owner, name = full_name.split("/")
        self.repositories[full_name] = {
            "id": len(self.repositories) + 1000,
            "name": name,
            "full_name": full_name,
            "owner": {"login": owner},
            "default_branch": default_branch,
            "private": private,
            "archived": archived,
            "permissions": {"admin": False, "push": push, "pull": True},
        }
        self.installation_repos[installation_id].append(full_name)
        tree_sha = self._store_tree({})
        sha = self._store_commit(
            tree_sha=tree_sha,
            message="chore: initial commit",
            parents=[],
            author=("kirasync2748", f"kirasync2748@{_NOREPLY}"),
            verified=False,
            reason="unsigned",
        )
        self.refs[(full_name, f"heads/{default_branch}")] = sha
        return full_name

    # -- helpers -----------------------------------------------------------

    def _default_author(self) -> dict[str, str]:
        if self.bot_author_override is not None:
            name, email = self.bot_author_override
        else:
            name, email = f"{self.slug}[bot]", f"{self.bot_user_id}+{self.slug}[bot]@{_NOREPLY}"
        return {"name": name, "email": email, "date": datetime.now(UTC).isoformat()}

    def _store_tree(self, entries: dict[str, tuple[str, str]]) -> str:
        digest = hashlib.sha1(
            json.dumps(sorted((p, c, m) for p, (c, m) in entries.items())).encode()
        ).hexdigest()
        sha = f"tree{digest[:36]}"
        self.trees[sha] = dict(entries)
        return sha

    def _store_commit(
        self,
        *,
        tree_sha: str,
        message: str,
        parents: list[str],
        author: tuple[str, str] | None,
        verified: bool,
        reason: str,
    ) -> str:
        self._commit_counter += 1
        sha = f"{self._commit_counter:040x}"
        git_author = (
            {"name": author[0], "email": author[1], "date": datetime.now(UTC).isoformat()}
            if author is not None
            else self._default_author()
        )
        git_committer = (
            {"name": "GitHub", "email": "noreply@github.com", "date": git_author["date"]}
            if verified and author is None
            else dict(git_author)
        )
        self.commits[sha] = {
            "sha": sha,
            "tree": {"sha": tree_sha},
            "message": message,
            "parents": [{"sha": parent} for parent in parents],
            "parent_shas": list(parents),
            "author": git_author,
            "committer": git_committer,
            "verification": {
                "verified": verified,
                "reason": reason,
                "signature": "-----BEGIN PGP SIGNATURE-----\nfake\n-----END PGP SIGNATURE-----"
                if verified
                else None,
                "payload": None,
                "verified_at": datetime.now(UTC).isoformat() if verified else None,
            },
        }
        return sha

    def _paginate(self, items: list[Any], query: dict[str, str], path: str) -> httpx.Response:
        per_page = min(int(query.get("per_page", 30)), self.max_page_size)
        page = int(query.get("page", 1))
        start = (page - 1) * per_page
        chunk = items[start : start + per_page]
        headers = {}
        if start + per_page < len(items):
            headers["link"] = (
                f'<https://api.github.com{path}?per_page={per_page}&page={page + 1}>; rel="next"'
            )
        return self._json(200, chunk, headers=headers)

    @staticmethod
    def _json(status: int, payload: Any, headers: dict[str, str] | None = None) -> httpx.Response:
        return httpx.Response(status, json=payload, headers=headers or {})

    @staticmethod
    def _auth_kind(header: str) -> str:
        value = header.removeprefix("Bearer ").strip()
        if value.startswith("ghs_"):
            return "installation"
        if value.count(".") == 2:
            return "jwt"
        return "unknown"

    def _token_scope(self, header: str) -> dict[str, Any] | None:
        return self.tokens.get(header.removeprefix("Bearer ").strip())

    def _can_access(self, header: str, full_name: str) -> bool:
        scope = self._token_scope(header)
        if scope is None:
            return False
        allowed = scope["repositories"]
        return allowed is None or full_name.split("/")[1] in allowed

    # -- request routing ---------------------------------------------------

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = urlsplit(str(request.url))
        raw_path = url.path
        path = unquote(raw_path)
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        body: dict[str, Any] = {}
        if request.content:
            body = json.loads(request.content)

        auth = request.headers.get("authorization", "")
        self.calls.append(
            {
                "method": request.method,
                "path": path,
                "raw_path": raw_path,
                "body": body,
                "authorization": auth,
            }
        )
        is_public_user_lookup = (
            request.method == "GET" and re.fullmatch(r"/users/[^/]+", path) is not None
        )
        if not auth.startswith("Bearer ") and not is_public_user_lookup:
            return self._json(401, {"message": "Requires authentication"})
        return self._route(request.method, path, query, body, auth)

    def _route(
        self, method: str, path: str, query: dict[str, str], body: dict[str, Any], auth: str
    ) -> httpx.Response:
        kind = self._auth_kind(auth)

        if path == "/app" and method == "GET":
            if kind != "jwt":
                return self._json(401, {"message": "A JSON web token is required"})
            return self._json(
                200,
                {
                    "id": self.app_id,
                    "slug": self.slug,
                    "name": self.slug,
                    "owner": {"login": "kirasync2748"},
                    "html_url": f"https://github.com/apps/{self.slug}",
                },
            )

        if path == "/app/installations" and method == "GET":
            if kind != "jwt":
                return self._json(401, {"message": "A JSON web token is required"})
            return self._paginate(list(self.installations.values()), query, path)

        match = re.fullmatch(r"/app/installations/(\d+)", path)
        if match and method == "GET":
            installation = self.installations.get(int(match.group(1)))
            if installation is None:
                return self._json(404, {"message": "Not Found"})
            return self._json(200, installation)

        match = re.fullmatch(r"/app/installations/(\d+)/access_tokens", path)
        if match and method == "POST":
            if kind != "jwt":
                return self._json(401, {"message": "A JSON web token is required"})
            installation_id = int(match.group(1))
            installation = self.installations.get(installation_id)
            if installation is None:
                return self._json(404, {"message": "Not Found"})
            if installation["suspended_at"]:
                return self._json(403, {"message": "This installation is suspended"})
            repositories = body.get("repositories")
            if repositories:
                available = {
                    name.split("/")[1] for name in self.installation_repos[installation_id]
                }
                unknown = sorted(set(repositories) - available)
                if unknown:
                    return self._json(
                        422, {"message": f"Repository not accessible: {', '.join(unknown)}"}
                    )
            self._token_counter += 1
            token = f"ghs_faketoken{self._token_counter:04d}abcdefghijklmnop"
            self.tokens[token] = {
                "installation_id": installation_id,
                "repositories": list(repositories) if repositories else None,
            }
            self.token_requests.append(
                {
                    "installation_id": installation_id,
                    "repositories": repositories,
                    "permissions": body.get("permissions"),
                }
            )
            return self._json(
                201,
                {
                    "token": token,
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1))
                    .isoformat()
                    .replace("+00:00", "Z"),
                    "permissions": body.get("permissions") or installation["permissions"],
                    "repository_selection": installation["repository_selection"],
                    "repositories": [
                        self.repositories[f"kirasync2748/{name}"]
                        for name in (repositories or [])
                        if f"kirasync2748/{name}" in self.repositories
                    ],
                },
            )

        match = re.fullmatch(r"/users/([^/]+)/installation", path)
        if match and method == "GET":
            for installation in self.installations.values():
                if installation["account"]["login"] == match.group(1):
                    return self._json(200, installation)
            return self._json(404, {"message": "Not Found"})

        match = re.fullmatch(r"/users/([^/]+)", path)
        if match and method == "GET":
            if auth and kind == "jwt":
                return self._json(401, {"message": "App JWTs cannot authenticate user lookups"})
            login = match.group(1)
            if not login.endswith("[bot]") or not login.startswith(self.slug):
                return self._json(200, {"id": 5, "login": login, "type": "User"})
            return self._json(
                200, {"id": self.bot_user_id, "login": f"{self.slug}[bot]", "type": "Bot"}
            )

        match = re.fullmatch(r"/repos/([^/]+)/([^/]+)/installation", path)
        if match and method == "GET":
            if kind != "jwt":
                return self._json(401, {"message": "A JSON web token is required"})
            full_name = f"{match.group(1)}/{match.group(2)}"
            for installation_id, repos in self.installation_repos.items():
                if full_name in repos:
                    return self._json(200, self.installations[installation_id])
            return self._json(404, {"message": "Not Found"})

        if path == "/installation/repositories" and method == "GET":
            scope = self._token_scope(auth)
            if scope is None:
                return self._json(401, {"message": "Bad credentials"})
            names = self.installation_repos.get(scope["installation_id"], [])
            allowed = scope["repositories"]
            items = [
                self.repositories[name]
                for name in names
                if allowed is None or name.split("/")[1] in allowed
            ]
            response = self._paginate(items, query, path)
            payload = json.loads(response.content)
            payload = {"total_count": len(items), "repositories": payload}
            return self._json(200, payload, headers=dict(response.headers))

        match = re.fullmatch(r"/repos/([^/]+)/([^/]+)", path)
        if match and method == "GET":
            full_name = f"{match.group(1)}/{match.group(2)}"
            if full_name not in self.repositories:
                return self._json(404, {"message": "Not Found"})
            if not self._can_access(auth, full_name):
                return self._json(403, {"message": "Resource not accessible by integration"})
            return self._json(200, self.repositories[full_name])

        match = re.fullmatch(r"/repos/([^/]+)/([^/]+)/git/ref/heads/(.+)", path)
        if match and method == "GET":
            full_name = f"{match.group(1)}/{match.group(2)}"
            sha = self.refs.get((full_name, f"heads/{match.group(3)}"))
            if sha is None:
                return self._json(404, {"message": "Not Found"})
            return self._json(
                200,
                {"ref": f"refs/heads/{match.group(3)}", "object": {"sha": sha, "type": "commit"}},
            )

        match = re.fullmatch(r"/repos/([^/]+)/([^/]+)/git/refs", path)
        if match and method == "POST":
            full_name = f"{match.group(1)}/{match.group(2)}"
            ref = body["ref"].removeprefix("refs/")
            key = (full_name, ref)
            if key in self.refs:
                return self._json(422, {"message": "Reference already exists"})
            if body["sha"] not in self.commits:
                return self._json(422, {"message": "Object does not exist"})
            self.refs[key] = body["sha"]
            self.ref_creations.append(
                {"repository": full_name, "ref": body["ref"], "sha": body["sha"]}
            )
            return self._json(201, {"ref": body["ref"], "object": {"sha": body["sha"]}})

        match = re.fullmatch(r"/repos/([^/]+)/([^/]+)/git/refs/heads/(.+)", path)
        if match and method == "PATCH":
            full_name = f"{match.group(1)}/{match.group(2)}"
            key = (full_name, f"heads/{match.group(3)}")
            if self.conflicts_before_success:
                self.conflicts_before_success -= 1
                return self._json(422, {"message": "Update is not a fast forward"})
            current = self.refs.get(key)
            new_sha = body["sha"]
            if new_sha not in self.commits:
                return self._json(422, {"message": "Object does not exist"})
            parents = self.commits[new_sha]["parent_shas"]
            if not body.get("force") and current is not None and parents[:1] != [current]:
                return self._json(422, {"message": "Update is not a fast forward"})
            self.refs[key] = new_sha
            self.ref_updates.append(
                {
                    "repository": full_name,
                    "branch": match.group(3),
                    "sha": new_sha,
                    "force": bool(body.get("force")),
                }
            )
            return self._json(
                200, {"ref": f"refs/heads/{match.group(3)}", "object": {"sha": new_sha}}
            )

        match = re.fullmatch(r"/repos/([^/]+)/([^/]+)/git/commits/([0-9a-f]+)", path)
        if match and method == "GET":
            commit = self.commits.get(match.group(3))
            if commit is None:
                return self._json(404, {"message": "Not Found"})
            return self._json(200, commit)

        match = re.fullmatch(r"/repos/([^/]+)/([^/]+)/git/commits", path)
        if match and method == "POST":
            full_name = f"{match.group(1)}/{match.group(2)}"
            if not self._can_access(auth, full_name):
                return self._json(403, {"message": "Resource not accessible by integration"})
            self.commit_requests.append(body)
            custom_identity = any(key in body for key in ("author", "committer", "signature"))
            verified = self.sign_commits and not custom_identity
            author = body.get("author")
            sha = self._store_commit(
                tree_sha=body["tree"],
                message=body["message"],
                parents=list(body.get("parents") or []),
                author=(author["name"], author["email"]) if author else None,
                verified=verified,
                reason="valid" if verified else "unsigned",
            )
            return self._json(201, self.commits[sha])

        match = re.fullmatch(r"/repos/([^/]+)/([^/]+)/git/blobs", path)
        if match and method == "POST":
            full_name = f"{match.group(1)}/{match.group(2)}"
            if not self._can_access(auth, full_name):
                return self._json(403, {"message": "Resource not accessible by integration"})
            self.blob_requests.append(body)
            if body.get("encoding") != "base64":
                return self._json(422, {"message": "The fake only stores base64 blobs"})
            content = base64.b64decode(body["content"])
            sha = "blob" + hashlib.sha1(content).hexdigest()[:36]
            self.blobs[sha] = content
            return self._json(201, {"sha": sha})

        match = re.fullmatch(r"/repos/([^/]+)/([^/]+)/git/trees", path)
        if match and method == "POST":
            full_name = f"{match.group(1)}/{match.group(2)}"
            if not self._can_access(auth, full_name):
                return self._json(403, {"message": "Resource not accessible by integration"})
            self.tree_requests.append(body)
            base_tree = body.get("base_tree")
            entries = dict(self.trees.get(base_tree, {}))
            for entry in body.get("tree") or []:
                if "sha" in entry:
                    if entry["sha"] is None:
                        entries.pop(entry["path"], None)
                    else:
                        entries[entry["path"]] = (
                            f"blob:{entry['sha']}",
                            entry.get("mode", "100644"),
                        )
                else:
                    entries[entry["path"]] = (entry["content"], entry.get("mode", "100644"))
            sha = self._store_tree(entries)
            return self._json(201, {"sha": sha, "tree": []})

        match = re.fullmatch(r"/repos/([^/]+)/([^/]+)/commits/([0-9a-f]+)", path)
        if match and method == "GET":
            full_name = f"{match.group(1)}/{match.group(2)}"
            if not self._can_access(auth, full_name):
                return self._json(403, {"message": "Resource not accessible by integration"})
            commit = self.commits.get(match.group(3))
            if commit is None:
                return self._json(404, {"message": "Not Found"})
            verified = commit["verification"]["verified"]
            if self.remote_verified is not None:
                verified = self.remote_verified
            is_bot = commit["author"]["name"].endswith("[bot]")
            return self._json(
                200,
                {
                    "sha": commit["sha"],
                    "author": {
                        "login": commit["author"]["name"] if is_bot else "kirasync2748",
                        "id": self.bot_user_id if is_bot else 1,
                        "type": "Bot" if is_bot else "User",
                    },
                    "commit": {
                        "author": commit["author"],
                        "committer": commit["committer"],
                        "message": commit["message"],
                        "verification": {**commit["verification"], "verified": verified},
                    },
                },
            )

        return self._json(404, {"message": f"No fake route for {method} {path}"})
