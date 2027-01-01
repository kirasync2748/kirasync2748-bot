"""Shared fixtures: a real RSA key, a fake GitHub, and app factories."""

from __future__ import annotations

import io
import time
from collections.abc import Callable, Iterator

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from kirasync_bot import AppCredentials, AuditLogger, GitHubApp, Settings
from tests.fake_github import FakeGitHub


class FakeClock:
    """A controllable clock for token and JWT expiry tests."""

    def __init__(self, now: float | None = None) -> None:
        self.now = time.time() if now is None else now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(scope="session")
def rsa_private_key_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


@pytest.fixture(scope="session")
def rsa_public_key_pem(rsa_private_key_pem: str) -> str:
    key = serialization.load_pem_private_key(rsa_private_key_pem.encode(), password=None)
    return (
        key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )


@pytest.fixture
def fake() -> FakeGitHub:
    github = FakeGitHub()
    github.add_installation()
    github.add_repository("kirasync2748/demo")
    return github


@pytest.fixture
def audit_stream() -> io.StringIO:
    return io.StringIO()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def app_factory(
    fake: FakeGitHub,
    rsa_private_key_pem: str,
    audit_stream: io.StringIO,
) -> Iterator[Callable[..., GitHubApp]]:
    created: list[GitHubApp] = []

    def build(
        *,
        clock: Callable[[], float] = time.time,
        confirm: bool = True,
        max_attempts: int = 3,
    ) -> GitHubApp:
        settings = Settings(
            credentials=AppCredentials(app_id=fake.app_id, private_key=rsa_private_key_pem),
            api_url="https://api.github.com",
        )
        instance = GitHubApp(
            settings,
            transport=httpx.MockTransport(fake.handler),
            identity_token="test-identity-token",
            audit=AuditLogger(stream=audit_stream, app_id=fake.app_id),
            clock=clock,
            confirm_commits=confirm,
            max_commit_attempts=max_attempts,
            sleep=lambda _seconds: None,
        )
        created.append(instance)
        return instance

    yield build
    for instance in created:
        instance.close()


@pytest.fixture
def app(app_factory: Callable[..., GitHubApp]) -> GitHubApp:
    return app_factory()
