"""Database fixtures. Tests that need Postgres are skipped when it is not reachable."""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, create_engine, text

from zyrox.common.config import get_settings
from zyrox.common.db import make_engine


@pytest.fixture(autouse=True)
def tests_use_the_fake_model(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A developer's `.env` may point at a real Ollama; no test may call it."""
    monkeypatch.setenv("LLM_MODE", "fake")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@dataclass(frozen=True)
class TwoTenants:
    a: UUID
    b: UUID
    user_a: UUID
    user_b: UUID
    email_a: str
    email_b: str


@pytest.fixture(scope="session")
def owner_engine() -> Iterator[Engine]:
    engine = create_engine(
        get_settings().migration_database_url.get_secret_value(),
        connect_args={"connect_timeout": 3},
    )
    try:
        with engine.connect() as connection:
            connection.execute(text("select 1 from tenants limit 1"))
    except Exception as error:
        engine.dispose()
        if os.environ.get("REQUIRE_DB"):
            raise  # the stack job has a database, so a missing one is a failure, not a skip
        pytest.skip(
            f"no migrated Postgres reachable (run `make up migrate`): {type(error).__name__}"
        )
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app_engine(owner_engine: Engine) -> Iterator[Engine]:
    engine = make_engine()
    yield engine
    engine.dispose()


@pytest.fixture
def two_tenants(owner_engine: Engine) -> Iterator[TwoTenants]:
    """Tenants A and B, each with one user, session, settings row and audit event."""
    ids = {name: uuid4() for name in ("a", "b")}
    users = {name: uuid4() for name in ("a", "b")}
    emails = {name: f"{name}-{uuid4().hex[:8]}@example.test" for name in ("a", "b")}
    with owner_engine.begin() as connection:
        for name in ("a", "b"):
            connection.execute(
                text("insert into tenants (id, name) values (:id, :name)"),
                {"id": ids[name], "name": f"Tenant {name.upper()}"},
            )
            connection.execute(
                text(
                    "insert into users (id, tenant_id, email, name, role)"
                    " values (:id, :t, :email, :name, 'admin')"
                ),
                {"id": users[name], "t": ids[name], "email": emails[name], "name": f"User {name}"},
            )
            connection.execute(
                text(
                    "insert into user_sessions (tenant_id, user_id, refresh_hash, expires_at)"
                    " values (:t, :u, :h, now() + interval '1 hour')"
                ),
                {"t": ids[name], "u": users[name], "h": uuid4().hex},
            )
            connection.execute(
                text("insert into tenant_settings (tenant_id) values (:t)"), {"t": ids[name]}
            )
            connection.execute(
                text(
                    "insert into audit_events (tenant_id, actor_kind, action, result)"
                    " values (:t, 'system', 'test.seed', 'ok')"
                ),
                {"t": ids[name]},
            )
    yield TwoTenants(ids["a"], ids["b"], users["a"], users["b"], emails["a"], emails["b"])
    with owner_engine.begin() as connection:
        for table in ("audit_events", "tenant_settings", "user_sessions", "users"):
            connection.execute(
                text(f"delete from {table} where tenant_id in (:a, :b)"),  # noqa: S608
                {"a": ids["a"], "b": ids["b"]},
            )
        connection.execute(
            text("delete from tenants where id in (:a, :b)"), {"a": ids["a"], "b": ids["b"]}
        )
