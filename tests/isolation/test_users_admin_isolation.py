# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 3a: the invite columns on `users` follow the table's RLS. One tenant can neither read nor
change the invite token hash or expiry of another tenant's person, and with no tenant set nothing
is visible. The API-level checks are in tests/integration/test_users_admin_api.py.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.helpers import Person
from zyrox.common.db import tenant_session

HASH_A, HASH_B = "a" * 64, "b" * 64


@dataclass(frozen=True)
class Two:
    a: UUID
    b: UUID
    user_a: UUID
    user_b: UUID


@pytest.fixture
def two(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Two]:
    one, other = make_person(role="admin"), make_person(role="admin")
    ids: list[UUID] = []
    with owner_engine.begin() as c:
        for person, token in ((one, HASH_A), (other, HASH_B)):
            ids.append(
                c.execute(
                    text(
                        "insert into users (tenant_id, email, name, role, status,"
                        " invite_token_hash, invite_expires_at) values (:t, :e, 'Invented Person',"
                        " 'agent', 'invited', :h, now() + interval '7 days') returning id"
                    ),
                    {
                        "t": person.tenant_id,
                        "e": f"inv-{token[0]}-{person.tenant_id}@example.test",
                        "h": token,
                    },
                ).scalar_one()
            )
    yield Two(one.tenant_id, other.tenant_id, ids[0], ids[1])


def test_a_tenant_reads_only_its_own_invite_columns(app_engine: Engine, two: Two) -> None:
    query = text("select invite_token_hash from users where invite_token_hash is not null")
    with tenant_session(app_engine, two.a) as s:
        assert {r.invite_token_hash for r in s.execute(query)} == {HASH_A}
    with tenant_session(app_engine, two.b) as s:
        assert {r.invite_token_hash for r in s.execute(query)} == {HASH_B}


def test_a_tenant_cannot_read_another_tenants_invite_by_id(app_engine: Engine, two: Two) -> None:
    with tenant_session(app_engine, two.a) as s:
        found = s.execute(
            text("select invite_token_hash, invite_expires_at from users where id = :u"),
            {"u": two.user_b},
        ).all()
    assert found == []


def test_a_tenant_cannot_change_or_clear_another_tenants_invite(
    app_engine: Engine, owner_engine: Engine, two: Two
) -> None:
    with tenant_session(app_engine, two.a) as s:
        result = s.execute(
            text(
                "update users set invite_token_hash = 'x', invite_expires_at = null,"
                " status = 'disabled' where id = :u"
            ),
            {"u": two.user_b},
        )
        changed = result.rowcount  # type: ignore[attr-defined]
    assert changed == 0
    with owner_engine.connect() as c:
        row = c.execute(
            text("select status, invite_token_hash, invite_expires_at from users where id = :u"),
            {"u": two.user_b},
        ).one()
    assert (row.status, row.invite_token_hash) == ("invited", HASH_B)
    assert row.invite_expires_at is not None


def test_a_session_with_no_tenant_sees_no_invites(app_engine: Engine, two: Two) -> None:
    with app_engine.connect() as c:
        rows = c.execute(
            text("select invite_token_hash from users where invite_token_hash is not null")
        ).all()
    assert rows == []
