"""M4.5a: `customer_sources` stays inside one tenant (RLS, ADR-0023)."""

import json
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.customer_helpers import DEMO_MAPPING, Pair, add_source, pair  # noqa: F401
from zyrox.common.db import tenant_session


def test_a_tenant_sees_only_its_own_sources(app_engine: Engine, pair: Pair) -> None:  # noqa: F811
    with tenant_session(app_engine, pair.a) as s:
        own = s.execute(text("select count(*) from customer_sources")).scalar_one()
        other = s.execute(
            text("select count(*) from customer_sources where tenant_id = :b"), {"b": pair.b}
        ).scalar_one()
        by_id = s.execute(
            text("select count(*) from customer_sources where id = :i"), {"i": pair.source_b}
        ).scalar_one()
    assert (own, other, by_id) == (1, 0, 0)


def test_no_tenant_set_means_no_rows(app_engine: Engine, pair: Pair) -> None:  # noqa: F811
    with app_engine.connect() as c:
        assert c.execute(text("select count(*) from customer_sources")).scalar_one() == 0


def test_row_level_security_is_forced_on_the_table(owner_engine: Engine) -> None:
    with owner_engine.connect() as c:
        enabled = c.execute(
            text("select relrowsecurity from pg_class where relname = 'customer_sources'")
        ).scalar_one()
        policies = c.execute(
            text("select count(*) from pg_policies where tablename = 'customer_sources'")
        ).scalar_one()
    assert enabled is True
    assert policies >= 1


def test_a_tenant_cannot_add_a_source_for_another_tenant(
    app_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(app_engine, pair.a) as s,
    ):
        s.execute(
            text(
                "insert into customer_sources (tenant_id, type, display_name, secret_ref, mapping)"
                " values (:t, 'postgres', 'x', 'env:X', cast(:m as jsonb))"
            ),
            {"t": pair.b, "m": json.dumps(DEMO_MAPPING)},
        )


def test_a_tenant_can_add_its_own_source(app_engine: Engine, pair: Pair) -> None:  # noqa: F811
    with tenant_session(app_engine, pair.a) as s:
        s.execute(
            text(
                "insert into customer_sources (tenant_id, type, display_name, secret_ref, mapping)"
                " values (:t, 'postgres', :n, 'env:X', cast(:m as jsonb))"
            ),
            {"t": pair.a, "n": f"Second {uuid4().hex[:6]}", "m": json.dumps(DEMO_MAPPING)},
        )
    with tenant_session(app_engine, pair.a) as s:
        assert s.execute(text("select count(*) from customer_sources")).scalar_one() == 2


def test_a_tenant_cannot_move_its_source_to_another_tenant(
    app_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(app_engine, pair.a) as s,
    ):
        s.execute(
            text("update customer_sources set tenant_id = :b where id = :i"),
            {"b": pair.b, "i": pair.source_a},
        )


@pytest.mark.parametrize(
    "change",
    [
        "update customer_sources set display_name = 'hacked', status = 'failed' where id = :i",
        "update customer_sources set secret_ref = 'env:STOLEN' where id = :i",
        "delete from customer_sources where id = :i",
    ],
)
def test_a_tenant_cannot_change_or_delete_another_tenants_source(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
    change: str,
) -> None:
    with tenant_session(app_engine, pair.a) as s:
        assert s.execute(text(change), {"i": pair.source_b}).rowcount == 0  # type: ignore[attr-defined]
    with owner_engine.connect() as c:
        row = c.execute(
            text("select display_name, status, secret_ref from customer_sources where id = :i"),
            {"i": pair.source_b},
        ).one()
    assert row.display_name.startswith("System ")
    assert row.status == "pending"
    assert row.secret_ref == "file:demo-customers-reader"  # noqa: S105  (a reference)


def test_two_tenants_may_each_have_an_active_source(
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    with owner_engine.begin() as c:
        c.execute(
            text("update customer_sources set status = 'active' where tenant_id in (:a, :b)"),
            {"a": pair.a, "b": pair.b},
        )
        n = c.execute(
            text(
                "select count(*) from customer_sources where status = 'active'"
                " and tenant_id in (:a, :b)"
            ),
            {"a": pair.a, "b": pair.b},
        ).scalar_one()
    assert n == 2
