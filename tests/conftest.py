"""Database fixtures. Tests that need Postgres are skipped when it is not reachable."""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests import testenv
from zyrox.common.config import get_settings
from zyrox.common.db import make_engine


def pytest_configure(config: pytest.Config) -> None:
    """Point a local run at the test database, bucket and Valkey index (not in CI).

    Runs before any test reads the settings. Environment variables beat `.env`, and child
    processes started by tests inherit them. The dev worker and API are not affected.
    """
    os.environ.update(testenv.derive_test_env(os.environ))
    get_settings.cache_clear()


def ensure_test_database() -> None:
    """Create the test database if missing and bring it to the newest migration (local only)."""
    from scripts import pg_admin
    from scripts.migrate_roundtrip import run_migrations

    url = make_url(get_settings().migration_database_url.get_secret_value())
    name = url.database or ""
    assert_safe_database(name)
    host, port = url.host or "127.0.0.1", url.port or 5432
    if not pg_admin.database_exists(host, port, name):
        pg_admin.create_database(host, port, name)
    run_migrations(url, ("up",))


def assert_safe_database(name: str) -> None:
    settings = get_settings()
    valkey_db = int(settings.valkey_url.rstrip("/").rsplit("/", 1)[-1] or 0)
    testenv.assert_safe_target(name, settings.s3_bucket, valkey_db, ci=testenv.is_ci(os.environ))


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
    in_ci = testenv.is_ci(os.environ)
    if not in_ci:
        # Refuse before touching anything if the redirect did not take effect.
        assert_safe_database(
            make_url(get_settings().migration_database_url.get_secret_value()).database or ""
        )
    engine = create_engine(
        get_settings().migration_database_url.get_secret_value(),
        connect_args={"connect_timeout": 3},
    )
    try:
        if not in_ci:
            ensure_test_database()
        with engine.connect() as connection:
            if not in_ci:
                assert_safe_database(
                    connection.execute(text("select current_database()")).scalar_one()
                )
            connection.execute(text("select 1 from tenants limit 1"))
    except testenv.TestTargetError:
        engine.dispose()
        raise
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
