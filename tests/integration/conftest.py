"""Fixtures for the sign-in tests on the real database."""

import os
from collections.abc import Callable, Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.deps import get_engine
from apps.api.main import app
from tests.integration.helpers import PASSWORD, Person
from tests.testenv import TestTargetError
from zyrox.auth import passwords, tokens, totp
from zyrox.common.config import get_settings
from zyrox.common.storage import ObjectStore


@pytest.fixture
def client(app_engine: Engine) -> Iterator[TestClient]:
    app.dependency_overrides[get_engine] = lambda: app_engine
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def make_person(owner_engine: Engine) -> Iterator[Callable[..., Person]]:
    """Create sign-in users in their own tenants, and remove everything afterwards."""
    tenants: list[UUID] = []

    def make(*, mfa: bool = True, status: str = "active", role: str = "supervisor") -> Person:
        email = f"p-{uuid4().hex[:10]}@example.test"
        secret = totp.new_secret()
        with owner_engine.begin() as connection:
            tenant = connection.execute(
                text("insert into tenants (name) values ('Test Co') returning id")
            ).scalar_one()
            tenants.append(tenant)
            connection.execute(
                text(
                    "insert into users (tenant_id, email, name, role, status, password_hash,"
                    " mfa_secret_enc, mfa_enabled) values (:t, :e, 'Test Person', :role,"
                    " :s, :p, :m, :f)"
                ),
                {
                    "t": tenant,
                    "e": email,
                    "s": status,
                    "p": passwords.hash_password(PASSWORD),
                    "m": tokens.encrypt_secret(secret) if mfa else None,
                    "f": mfa,
                    "role": role,
                },
            )
        return Person(email, PASSWORD, secret, tenant)

    yield make
    with owner_engine.begin() as connection:
        for tenant in tenants:
            for table in (
                "llm_calls",
                "eval_runs",
                "audit_events",
                "topics",
                "user_sessions",
                "tenant_settings",
                "users",
            ):
                connection.execute(
                    text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                    {"t": tenant},
                )
            connection.execute(text("delete from tenants where id = :t"), {"t": tenant})


@pytest.fixture(scope="session")
def store() -> Iterator[ObjectStore]:
    """A real S3 bucket (the local server from docker-compose) used only by the tests."""
    settings = get_settings().model_copy(update={"s3_bucket": f"test-{uuid4().hex[:12]}"})
    if settings.s3_bucket == "zyrox-local":
        raise TestTargetError("tests must never use the dev bucket 'zyrox-local'")
    object_store = ObjectStore.from_settings(settings)
    try:
        object_store.ensure_bucket()
    except Exception as error:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip(f"no S3 server reachable (run `make up`): {type(error).__name__}")
    yield object_store
    for key in object_store.list_keys(""):
        object_store.delete(key)
    object_store._client.delete_bucket(Bucket=object_store.bucket)


IMAP_HOST = os.environ.get("IMAP_TEST_HOST", "127.0.0.1")
IMAP_PORT = int(os.environ.get("IMAP_TEST_PORT", "3143"))
IMAP_USER = "imap-test"
IMAP_PASSWORD = "imap-test"  # noqa: S105  (the fake mailbox in docker-compose.yml)


@pytest.fixture(scope="session")
def imap_server() -> Iterator[tuple[str, int]]:
    """The local IMAP server from docker-compose (GreenMail)."""
    import imaplib

    try:
        imaplib.IMAP4(IMAP_HOST, IMAP_PORT, timeout=3).logout()
    except Exception as error:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip(f"no IMAP server reachable (run `make up`): {type(error).__name__}")
    yield IMAP_HOST, IMAP_PORT
