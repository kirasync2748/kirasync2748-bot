"""REST client behaviour: pagination, retries and error mapping."""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from kirasync_bot.client import GitHubClient, _next_link
from kirasync_bot.errors import GitHubAPIError

Handler = Callable[[httpx.Request], httpx.Response]


def _client(handler: Handler, **kwargs: object) -> GitHubClient:
    return GitHubClient(
        token="test-token",
        base_url="https://api.github.com",
        transport=httpx.MockTransport(handler),
        sleep=lambda _seconds: None,
        **kwargs,
    )


def test_next_link_finds_the_next_page():
    header = (
        '<https://api.github.com/items?page=2>; rel="next", '
        '<https://api.github.com/items?page=5>; rel="last"'
    )

    assert _next_link(header) == "https://api.github.com/items?page=2"


def test_next_link_accepts_extra_parameters():
    header = '<https://api.github.com/items?page=2>; rel="next"; type="application/json"'

    assert _next_link(header) == "https://api.github.com/items?page=2"


def test_next_link_returns_none_without_a_next_relation():
    assert _next_link(None) is None
    assert _next_link('<https://api.github.com/items?page=5>; rel="last"') is None


def test_get_retries_a_server_error():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(503, json={"message": "unavailable"})
        return httpx.Response(200, json={"ok": True})

    with _client(handler, max_retries=1) as client:
        assert client.get("/thing") == {"ok": True}

    assert len(calls) == 2


def test_get_gives_up_after_the_retry_budget():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"message": "boom"})

    with _client(handler, max_retries=1) as client, pytest.raises(GitHubAPIError) as exc:
        client.get("/thing")

    assert exc.value.status == 500
    assert exc.value.method == "GET"


def test_post_is_not_retried():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500, json={"message": "boom"})

    with _client(handler, max_retries=3) as client, pytest.raises(GitHubAPIError):
        client.post("/thing", json_body={})

    assert len(calls) == 1


def test_invalid_json_is_reported():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    with _client(handler) as client, pytest.raises(GitHubAPIError, match="not valid JSON"):
        client.get("/thing")


def test_transport_error_is_wrapped():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    with _client(handler) as client, pytest.raises(GitHubAPIError) as exc:
        client.get("/thing")

    assert exc.value.status == 0


def test_pagination_follows_the_link_header():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json=[{"id": 2}])
        return httpx.Response(
            200,
            json=[{"id": 1}],
            headers={"link": '<https://api.github.com/items?page=2>; rel="next"'},
        )

    with _client(handler) as client:
        assert [item["id"] for item in client.paginate("/items")] == [1, 2]


def test_pagination_with_a_key_reads_the_list():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [{"id": 1}]})

    with _client(handler) as client:
        assert list(client.paginate("/items", key="items")) == [{"id": 1}]


def test_pagination_rejects_cross_origin_next_link():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[{"id": 1}],
            headers={"link": '<https://evil.example.com/items?page=2>; rel="next"'},
        )

    with _client(handler) as client, pytest.raises(GitHubAPIError, match="different origin"):
        list(client.paginate("/items"))


def test_pagination_rejects_looping_next_link():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[{"id": 1}],
            headers={"link": '<https://api.github.com/items?page=1>; rel="next"'},
        )

    with _client(handler) as client, pytest.raises(GitHubAPIError, match="loop"):
        list(client.paginate("/items"))


def test_get_retries_429_using_retry_after_header():
    sleeps: list[float] = []
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"Retry-After": "3"}, json={"message": "slow down"})
        return httpx.Response(200, json={"ok": True})

    client = GitHubClient(
        token="test-token",
        base_url="https://api.github.com",
        transport=httpx.MockTransport(handler),
        sleep=sleeps.append,
        max_retries=1,
    )
    try:
        assert client.get("/thing") == {"ok": True}
    finally:
        client.close()

    assert sleeps == [3.0]


def test_get_retries_transient_transport_error():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("temporary glitch")
        return httpx.Response(200, json={"ok": True})

    with _client(handler, max_retries=1) as client:
        assert client.get("/thing") == {"ok": True}

    assert calls == 2


def test_on_unauthorized_refreshes_token_once():
    tokens = iter(["stale-token", "fresh-token"])
    seen_auth: list[str] = []
    invalidated: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers["authorization"]
        seen_auth.append(auth)
        if auth == "Bearer stale-token":
            return httpx.Response(401, json={"message": "Bad credentials"})
        return httpx.Response(200, json={"ok": True})

    def on_unauthorized(failed: str) -> bool:
        invalidated.append(failed)
        return True

    client = GitHubClient(
        token_provider=lambda: next(tokens),
        on_unauthorized=on_unauthorized,
        base_url="https://api.github.com",
        transport=httpx.MockTransport(handler),
        sleep=lambda _seconds: None,
    )
    try:
        assert client.get("/thing") == {"ok": True}
    finally:
        client.close()

    assert invalidated == ["stale-token"]
    assert seen_auth == ["Bearer stale-token", "Bearer fresh-token"]


def test_negative_max_retries_is_rejected():
    with pytest.raises(ValueError, match="non-negative"):
        GitHubClient(token="t", max_retries=-1)


def test_passing_both_token_and_provider_is_rejected():
    with pytest.raises(ValueError, match="not both"):
        GitHubClient(token="t", token_provider=lambda: "p")


def test_retry_after_parser_handles_http_date_and_invalid_values():
    from datetime import UTC, datetime, timedelta
    from email.utils import format_datetime

    from kirasync_bot.client import MAX_RETRY_AFTER_SECONDS, _retry_after_seconds

    assert _retry_after_seconds(None) is None
    assert _retry_after_seconds("   ") is None
    assert _retry_after_seconds("not-a-date") is None
    assert _retry_after_seconds("999") == MAX_RETRY_AFTER_SECONDS
    future = format_datetime(datetime.now(UTC) + timedelta(seconds=5), usegmt=True)
    parsed = _retry_after_seconds(future)
    assert parsed is not None
    assert 0.0 <= parsed <= 6.0
