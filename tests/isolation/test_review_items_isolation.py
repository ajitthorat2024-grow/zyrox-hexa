"""M5.2b: `review_items` stays inside one tenant (RLS, composite keys, ADR-0023/0026)."""

from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.customer_helpers import Pair, pair  # noqa: F401
from tests.integration.fast_helpers import add_account, add_message
from tests.integration.review_helpers import REVIEW_INSERT, add_review_item
from zyrox.common.db import tenant_session


def _try_change(app: Engine, tenant: UUID, sql: str, params: dict[str, object]) -> int:
    """Rows changed; a refused statement (no grant) counts as 0 rows."""
    try:
        with tenant_session(app, tenant) as s:
            return s.execute(text(sql), params).rowcount  # type: ignore[attr-defined,no-any-return]
    except DBAPIError:
        return 0


def _seed(owner: Engine, pair: Pair) -> tuple[UUID, UUID]:  # noqa: F811
    return (
        add_review_item(owner, pair.a, pair.message_a),
        add_review_item(owner, pair.b, pair.message_b),
    )


def test_a_tenant_sees_only_its_own_review_items(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    _, item_b = _seed(owner_engine, pair)
    with tenant_session(app_engine, pair.a) as s:
        own = s.execute(text("select count(*) from review_items")).scalar_one()
        other = s.execute(
            text("select count(*) from review_items where id = :i"), {"i": item_b}
        ).scalar_one()
    assert (own, other) == (1, 0)


def test_no_tenant_set_means_no_review_items(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    _seed(owner_engine, pair)
    with app_engine.connect() as c:
        assert c.execute(text("select count(*) from review_items")).scalar_one() == 0


def test_row_level_security_is_on_for_review_items(owner_engine: Engine) -> None:
    with owner_engine.connect() as c:
        enabled = c.execute(
            text("select relrowsecurity from pg_class where relname = 'review_items'")
        ).scalar_one()
        policies = c.execute(
            text(
                "select count(*) from pg_policies where tablename = 'review_items'"
                " and policyname = 'tenant_isolation'"
            )
        ).scalar_one()
    assert enabled is True
    assert policies == 1


def test_a_tenant_cannot_store_a_review_item_for_another_tenant(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(app_engine, pair.b) as s,
    ):
        s.execute(text(REVIEW_INSERT), {"t": pair.a, "m": pair.message_a})


def test_a_review_item_cannot_point_at_another_tenants_message(
    app_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    with pytest.raises(DBAPIError), tenant_session(app_engine, pair.b) as s:
        s.execute(text(REVIEW_INSERT), {"t": pair.b, "m": pair.message_a})


def test_a_tenant_can_store_its_own_review_item(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    fresh = add_message(owner_engine, pair.a, add_account(owner_engine, pair.a))
    with tenant_session(app_engine, pair.a) as s:
        s.execute(text(REVIEW_INSERT), {"t": pair.a, "m": fresh})
    with tenant_session(app_engine, pair.a) as s:
        row = s.execute(
            text(
                "select status, source_kind, version from review_items"
                " where inbound_message_id = :m"
            ),
            {"m": fresh},
        ).one()
    assert (row.status, row.source_kind, row.version) == ("pending", "email", 1)


def test_a_tenant_cannot_update_another_tenants_review_item(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    _, item_b = _seed(owner_engine, pair)
    changed = _try_change(
        app_engine,
        pair.a,
        "update review_items set status = 'rejected' where id = :i",
        {"i": item_b},
    )
    with owner_engine.connect() as c:
        status = c.execute(
            text("select status from review_items where id = :i"), {"i": item_b}
        ).scalar_one()
    assert (changed, status) == (0, "pending")


def test_a_tenant_cannot_delete_another_tenants_review_item(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    _, item_b = _seed(owner_engine, pair)
    changed = _try_change(
        app_engine, pair.a, "delete from review_items where id = :i", {"i": item_b}
    )
    with owner_engine.connect() as c:
        left = c.execute(
            text("select count(*) from review_items where id = :i"), {"i": item_b}
        ).scalar_one()
    assert (changed, left) == (0, 1)


def test_a_tenant_cannot_move_its_review_item_to_another_tenant(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    item_a, _ = _seed(owner_engine, pair)
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(app_engine, pair.a) as s,
    ):
        s.execute(
            text("update review_items set tenant_id = :b where id = :i"),
            {"b": pair.b, "i": item_a},
        )


def test_a_tenant_can_decide_its_own_review_item(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    item_a, _ = _seed(owner_engine, pair)
    with tenant_session(app_engine, pair.a) as s:
        changed = s.execute(
            text(
                "update review_items set status = 'rejected', decision_reason = 'x' where id = :i"
            ),
            {"i": item_a},
        ).rowcount  # type: ignore[attr-defined]
    assert changed == 1


def test_the_app_role_can_read_and_insert_and_update_but_not_delete(app_engine: Engine) -> None:
    with app_engine.connect() as c:
        rights = c.execute(
            text(
                "select has_table_privilege(current_user, 'review_items', 'SELECT'),"
                " has_table_privilege(current_user, 'review_items', 'INSERT'),"
                " has_table_privilege(current_user, 'review_items', 'UPDATE'),"
                " has_table_privilege(current_user, 'review_items', 'DELETE')"
            )
        ).one()
    assert tuple(rights) == (True, True, True, False)
