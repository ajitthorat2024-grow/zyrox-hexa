"""M4.5a: `customer_links` stays inside one tenant (RLS, ADR-0023)."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.customer_helpers import Pair, add_link, pair  # noqa: F401
from tests.integration.fast_helpers import add_account, add_message
from zyrox.common.db import tenant_session

INSERT = (
    "insert into customer_links (message_id, tenant_id, customer_source_id, customer_ref,"
    " match_method, owner_verified) values (:m, :t, :s, 'CUST-0002', 'email', true)"
)


def test_a_tenant_sees_only_its_own_links(app_engine: Engine, pair: Pair) -> None:  # noqa: F811
    with tenant_session(app_engine, pair.a) as s:
        own = s.execute(text("select count(*) from customer_links")).scalar_one()
        other = s.execute(
            text("select count(*) from customer_links where message_id = :m"),
            {"m": pair.message_b},
        ).scalar_one()
    assert (own, other) == (1, 0)


def test_no_tenant_set_means_no_rows(app_engine: Engine, pair: Pair) -> None:  # noqa: F811
    with app_engine.connect() as c:
        assert c.execute(text("select count(*) from customer_links")).scalar_one() == 0


def test_row_level_security_is_on_for_the_table(owner_engine: Engine) -> None:
    with owner_engine.connect() as c:
        enabled = c.execute(
            text("select relrowsecurity from pg_class where relname = 'customer_links'")
        ).scalar_one()
        policies = c.execute(
            text("select count(*) from pg_policies where tablename = 'customer_links'")
        ).scalar_one()
    assert enabled is True
    assert policies >= 1


def test_a_tenant_cannot_store_a_link_for_another_tenant(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    fresh = add_message(owner_engine, pair.b, add_account(owner_engine, pair.b))
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(app_engine, pair.a) as s,
    ):
        s.execute(text(INSERT), {"m": fresh, "t": pair.b, "s": pair.source_b})


def test_a_link_cannot_point_at_another_tenants_message(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    """Tenant B writes a row of its own that names tenant A's mail: the database must refuse.

    The plan's DDL only checks `tenant_id` in the policy; a foreign key is not subject to RLS, so
    this needs the policy (or a composite key) to compare the message's tenant as well.
    """
    other_message = pair.message_a
    with owner_engine.begin() as c:
        c.execute(text("delete from customer_links where message_id = :m"), {"m": other_message})
    with pytest.raises(DBAPIError), tenant_session(app_engine, pair.b) as s:
        s.execute(text(INSERT), {"m": other_message, "t": pair.b, "s": pair.source_b})


def test_a_link_cannot_point_at_another_tenants_source(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    fresh = add_message(owner_engine, pair.b, add_account(owner_engine, pair.b))
    with pytest.raises(DBAPIError), tenant_session(app_engine, pair.b) as s:
        s.execute(text(INSERT), {"m": fresh, "t": pair.b, "s": pair.source_a})


def test_a_tenant_can_store_its_own_link(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    fresh = add_message(owner_engine, pair.a, add_account(owner_engine, pair.a))
    with tenant_session(app_engine, pair.a) as s:
        s.execute(text(INSERT), {"m": fresh, "t": pair.a, "s": pair.source_a})
    with tenant_session(app_engine, pair.a) as s:
        assert s.execute(text("select count(*) from customer_links")).scalar_one() == 2


@pytest.mark.parametrize(
    "change",
    [
        "update customer_links set owner_verified = false, match_method = 'none' where"
        " message_id = :m",
        "update customer_links set customer_ref = 'HIJACKED' where message_id = :m",
        "delete from customer_links where message_id = :m",
    ],
)
def test_a_tenant_cannot_change_or_delete_another_tenants_link(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
    change: str,
) -> None:
    with tenant_session(app_engine, pair.a) as s:
        assert s.execute(text(change), {"m": pair.message_b}).rowcount == 0  # type: ignore[attr-defined]
    with owner_engine.connect() as c:
        row = c.execute(
            text(
                "select customer_ref, match_method, owner_verified from customer_links"
                " where message_id = :m"
            ),
            {"m": pair.message_b},
        ).one()
    assert (row.customer_ref, row.match_method, row.owner_verified) == ("CUST-0001", "email", True)


def test_a_tenant_cannot_move_its_link_to_another_tenant(
    app_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(app_engine, pair.a) as s,
    ):
        s.execute(
            text("update customer_links set tenant_id = :b where message_id = :m"),
            {"b": pair.b, "m": pair.message_a},
        )


def test_a_link_for_tenant_a_is_not_found_by_tenant_b_on_an_unrelated_message(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    add_link(
        owner_engine,
        pair.a,
        add_message(owner_engine, pair.a, add_account(owner_engine, pair.a)),
        pair.source_a,
        method="none",
        ref=None,
        verified=False,
    )
    with tenant_session(app_engine, pair.b) as s:
        assert s.execute(text("select count(*) from customer_links")).scalar_one() == 1
