"""Row-Level Security on the real database: tenant A can never see or change tenant B's rows."""

from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy import CursorResult, Engine, text
from sqlalchemy.exc import DBAPIError

from tests.conftest import TwoTenants
from zyrox.common.db import tenant_session

TENANT_TABLES = ("users", "user_sessions", "tenant_settings", "audit_events")


def count(engine: Engine, tenant: object, sql: str) -> int:
    with tenant_session(engine, tenant) as session:  # type: ignore[arg-type]
        return int(session.execute(text(sql)).scalar_one())


@pytest.mark.parametrize("table", TENANT_TABLES)
def test_a_tenant_sees_only_its_own_rows(
    app_engine: Engine, two_tenants: TwoTenants, table: str
) -> None:
    sql = f"select count(*) from {table}"  # noqa: S608
    own = f"select count(*) from {table} where tenant_id = '{two_tenants.a}'"  # noqa: S608
    assert count(app_engine, two_tenants.a, sql) == count(app_engine, two_tenants.a, own) >= 1
    other = f"select count(*) from {table} where tenant_id = '{two_tenants.b}'"  # noqa: S608
    assert count(app_engine, two_tenants.a, other) == 0


def test_a_tenant_sees_only_its_own_tenant_row(app_engine: Engine, two_tenants: TwoTenants) -> None:
    assert count(app_engine, two_tenants.a, "select count(*) from tenants") == 1


@pytest.mark.parametrize("table", ("tenants", *TENANT_TABLES))
def test_no_tenant_set_means_no_rows(
    app_engine: Engine, two_tenants: TwoTenants, table: str
) -> None:
    with app_engine.connect() as connection:
        assert connection.execute(text(f"select count(*) from {table}")).scalar_one() == 0  # noqa: S608


def test_a_tenant_cannot_write_into_another_tenant(
    app_engine: Engine, two_tenants: TwoTenants
) -> None:
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(app_engine, two_tenants.a) as s,
    ):
        s.execute(
            text("insert into users (tenant_id, email, name, role) values (:t, :e, 'x', 'agent')"),
            {"t": two_tenants.b, "e": f"{uuid4().hex}@example.test"},
        )


def test_a_tenant_cannot_change_or_delete_another_tenants_rows(
    app_engine: Engine, two_tenants: TwoTenants
) -> None:
    with tenant_session(app_engine, two_tenants.a) as session:
        update = text("update users set name = 'hacked' where id = :id")
        delete = text("delete from users where id = :id")
        updated = cast(CursorResult[object], session.execute(update, {"id": two_tenants.user_b}))
        deleted = cast(CursorResult[object], session.execute(delete, {"id": two_tenants.user_b}))
    assert (updated.rowcount, deleted.rowcount) == (0, 0)


def test_the_audit_trail_is_append_only_for_the_app(
    app_engine: Engine, two_tenants: TwoTenants
) -> None:
    with tenant_session(app_engine, two_tenants.a) as session:
        session.execute(
            text(
                "insert into audit_events (tenant_id, actor_kind, action, result)"
                " values (:t, 'system', 'test.insert', 'ok')"
            ),
            {"t": two_tenants.a},
        )
    for statement in ("update audit_events set result = 'x'", "delete from audit_events"):
        with (
            pytest.raises(DBAPIError, match="permission denied"),
            tenant_session(app_engine, two_tenants.a) as s,
        ):
            s.execute(text(statement))


def test_sign_in_lookup_finds_one_user_without_a_tenant(
    app_engine: Engine, two_tenants: TwoTenants
) -> None:
    with app_engine.connect() as connection:
        found = connection.execute(
            text("select tenant_id from auth_find_user(:e)"), {"e": two_tenants.email_b.upper()}
        ).all()
        missing = connection.execute(
            text("select * from auth_find_user('nobody@example.test')")
        ).all()
    assert [row.tenant_id for row in found] == [two_tenants.b]
    assert missing == []


def test_the_app_role_cannot_bypass_row_level_security(
    app_engine: Engine, two_tenants: TwoTenants
) -> None:
    with app_engine.connect() as connection:
        role = connection.execute(
            text("select rolsuper or rolbypassrls from pg_roles where rolname = current_user")
        ).scalar_one()
    assert role is False
