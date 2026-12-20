"""PR D1: the users list query reads only the signed-in tenant's users (RLS on `users`).

The API-level check is in tests/integration/test_users_catalog_api.py. Same query shape as the plan
(D1-b): `select id, name, email, role from users where status <> 'disabled'`.
"""

from sqlalchemy import Engine, text

from tests.integration.customer_helpers import Pair, pair  # noqa: F401
from zyrox.common.db import tenant_session

LIST = "select id, email from users where status <> 'disabled' order by lower(name), id"


def add(owner: Engine, tenant: object, email: str) -> object:
    with owner.begin() as c:
        return c.execute(
            text(
                "insert into users (tenant_id, email, name, role) values"
                " (:t, :e, 'Invented Person', 'agent') returning id"
            ),
            {"t": tenant, "e": email},
        ).scalar_one()


def cleanup(owner: Engine, pair_: Pair) -> None:
    with owner.begin() as c:
        c.execute(text("delete from users where email like 'only-%@example.test'"))


def test_each_tenant_lists_only_its_own_users(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    try:
        add(owner_engine, pair.a, "only-a@example.test")
        add(owner_engine, pair.b, "only-b@example.test")
        with tenant_session(app_engine, pair.a) as s:
            seen_a = {r.email for r in s.execute(text(LIST))}
        with tenant_session(app_engine, pair.b) as s:
            seen_b = {r.email for r in s.execute(text(LIST))}
    finally:
        cleanup(owner_engine, pair)
    assert "only-a@example.test" in seen_a and "only-b@example.test" not in seen_a
    assert "only-b@example.test" in seen_b and "only-a@example.test" not in seen_b


def test_a_list_with_no_tenant_set_returns_nothing(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    try:
        add(owner_engine, pair.a, "only-a@example.test")
        with app_engine.connect() as c:
            assert list(c.execute(text(LIST))) == []  # RLS: no tenant set, no rows
    finally:
        cleanup(owner_engine, pair)


def test_one_tenant_cannot_read_anothers_user_by_id(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    try:
        theirs = add(owner_engine, pair.b, "only-b@example.test")
        with tenant_session(app_engine, pair.a) as s:
            rows = list(s.execute(text("select id from users where id = :i"), {"i": theirs}))
    finally:
        cleanup(owner_engine, pair)
    assert rows == []
