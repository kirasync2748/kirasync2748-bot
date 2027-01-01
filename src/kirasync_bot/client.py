"""Minimal GitHub REST client.

One place knows how to talk to the API, attach a token, retry idempotent
reads and raise typed errors. It never logs request headers, so installation
tokens and JWTs cannot leak into workflow output.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from .errors import GitHubAPIError

DEFAULT_API_URL = "https://api.github.com"
API_VERSION = "2026-03-10"
USER_AGENT = "kirasync2748-bot/1.0"
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_RETRIES = 3
MAX_RETRY_AFTER_SECONDS = 60.0
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})

TokenProvider = Callable[[], str]
UnauthorizedHandler = Callable[[str], bool]

_NEXT_LINK = re.compile(r'<([^>]+)>\s*;\s*[^,]*?\brel="next"')


def _next_link(link_header: str | None) -> str | None:
    """Return the ``rel="next"`` URL from a ``Link`` header, if present."""
    if not link_header:
        return None
    match = _NEXT_LINK.search(link_header)
    return match.group(1) if match else None


def _retry_after_seconds(value: str | None) -> float | None:
    """Parse a ``Retry-After`` header (delta-seconds or HTTP-date), capped."""
    if not value:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    try:
        delay = float(stripped)
    except ValueError:
        try:
            target = parsedate_to_datetime(stripped)
        except TypeError, ValueError, IndexError:
            return None
        if target.tzinfo is None:
            target = target.replace(tzinfo=UTC)
        delay = (target - datetime.now(UTC)).total_seconds()
    return max(0.0, min(delay, MAX_RETRY_AFTER_SECONDS))


def _same_origin(base_url: str, candidate: str) -> bool:
    """True when ``candidate`` is relative or shares scheme+netloc with ``base_url``."""
    parsed = urlsplit(candidate)
    if not parsed.scheme and not parsed.netloc:
        return True
    base = urlsplit(base_url)
    return (
        parsed.scheme.lower() == base.scheme.lower()
        and parsed.netloc.lower() == base.netloc.lower()
    )


class GitHubClient:
    """A thin, synchronous wrapper over the GitHub REST API."""

    def __init__(
        self,
        *,
        token: str | None = None,
        token_provider: TokenProvider | None = None,
        on_unauthorized: UnauthorizedHandler | None = None,
        base_url: str = DEFAULT_API_URL,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if token and token_provider:
            raise ValueError("pass either token or token_provider, not both")
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        self._static_token = token
        self._token_provider = token_provider
        self._on_unauthorized = on_unauthorized
        self._base_url = base_url.rstrip("/")
        self._max_retries = max_retries
        self._sleep = sleep
        self._http = httpx.Client(
            base_url=self._base_url,
            timeout=timeout,
            transport=transport,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": USER_AGENT,
                "X-GitHub-Api-Version": API_VERSION,
            },
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> GitHubClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _auth_token(self) -> str | None:
        if self._token_provider is not None:
            return self._token_provider()
        return self._static_token

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        expected: tuple[int, ...] = (200,),
        retry: bool = True,
    ) -> Any:
        """Send one request and return the decoded JSON body (or ``None``)."""
        payload, _ = self._request_raw(
            method, path, params=params, json_body=json_body, expected=expected, retry=retry
        )
        return payload

    def get(self, path: str, *, params: Mapping[str, Any] | None = None, **kwargs: Any) -> Any:
        return self.request("GET", path, params=params, expected=(200,), **kwargs)

    def post(self, path: str, *, json_body: Mapping[str, Any] | None = None, **kwargs: Any) -> Any:
        expected = kwargs.pop("expected", (201,))
        return self.request("POST", path, json_body=json_body, expected=expected, **kwargs)

    def patch(self, path: str, *, json_body: Mapping[str, Any] | None = None, **kwargs: Any) -> Any:
        expected = kwargs.pop("expected", (200,))
        return self.request("PATCH", path, json_body=json_body, expected=expected, **kwargs)

    def paginate(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        key: str | None = None,
        per_page: int = 100,
    ) -> Iterator[Any]:
        """Yield every item across pages, following the ``Link`` header."""
        request_params: dict[str, Any] = dict(params or {})
        request_params["per_page"] = per_page
        next_url: str | None = path
        seen_urls: set[str] = set()
        first_page = True
        while next_url:
            if not _same_origin(self._base_url, next_url):
                raise GitHubAPIError(
                    method="GET",
                    path=next_url,
                    status=0,
                    message="refusing to follow pagination link to a different origin",
                )
            if next_url in seen_urls:
                raise GitHubAPIError(
                    method="GET",
                    path=next_url,
                    status=0,
                    message="pagination loop detected in Link header",
                )
            seen_urls.add(next_url)
            payload, headers = self._request_raw(
                "GET", next_url, params=request_params if first_page else None
            )
            first_page = False
            items: Any = payload if key is None else (payload or {}).get(key)
            if isinstance(items, list):
                yield from items
            elif items is not None:
                yield items
            next_url = _next_link(headers.get("link"))

    def _request_raw(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        expected: tuple[int, ...] = (200,),
        retry: bool = True,
    ) -> tuple[Any, httpx.Headers]:
        token = self._auth_token()
        refreshed_auth = False
        attempt = 0
        while True:
            attempt += 1
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            try:
                response = self._http.request(
                    method, path, params=params, json=json_body, headers=headers
                )
            except httpx.HTTPError as exc:
                can_retry_transport = (
                    retry
                    and method == "GET"
                    and isinstance(exc, httpx.TransportError)
                    and attempt <= self._max_retries
                )
                if can_retry_transport:
                    self._sleep(min(0.5 * 2 ** (attempt - 1), 4.0))
                    continue
                raise GitHubAPIError(
                    method=method,
                    path=path,
                    status=0,
                    message=f"{type(exc).__name__} while calling GitHub",
                ) from exc

            if response.status_code in expected:
                if response.status_code == 204 or not response.content:
                    return None, response.headers
                try:
                    return response.json(), response.headers
                except ValueError as exc:
                    raise GitHubAPIError(
                        method=method,
                        path=path,
                        status=response.status_code,
                        message="response body was not valid JSON",
                        request_id=response.headers.get("x-github-request-id"),
                    ) from exc

            if (
                response.status_code == 401
                and token
                and not refreshed_auth
                and self._on_unauthorized is not None
                and self._on_unauthorized(token)
            ):
                refreshed_auth = True
                token = self._auth_token()
                attempt -= 1
                continue

            can_retry = (
                retry
                and method == "GET"
                and response.status_code in RETRY_STATUS
                and attempt <= self._max_retries
            )
            if can_retry:
                retry_after = (
                    _retry_after_seconds(response.headers.get("retry-after"))
                    if response.status_code == 429
                    else None
                )
                delay = (
                    retry_after if retry_after is not None else min(0.5 * 2 ** (attempt - 1), 4.0)
                )
                self._sleep(delay)
                continue
            raise self._api_error(method, path, response)

    @staticmethod
    def _api_error(method: str, path: str, response: httpx.Response) -> GitHubAPIError:
        message = "request failed"
        documentation_url = None
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            message = str(payload.get("message") or message)
            documentation_url = payload.get("documentation_url")
        return GitHubAPIError(
            method=method,
            path=path,
            status=response.status_code,
            message=message,
            request_id=response.headers.get("x-github-request-id"),
            documentation_url=documentation_url,
        )
