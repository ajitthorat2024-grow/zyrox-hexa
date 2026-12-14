"""M5.2b: `draft_replies` stays inside one tenant (RLS, composite keys, ADR-0023/0026)."""

from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.customer_helpers import Pair, pair  # noqa: F401
from tests.integration.review_helpers import DRAFT_INSERT, add_draft, add_review_item
from zyrox.common.db import tenant_session


def _try_change(app: Engine, tenant: UUID, sql: str, params: dict[str, object]) -> int:
    try:
        with tenant_session(app, tenant) as s:
            return s.execute(text(sql), params).rowcount  # type: ignore[attr-defined,no-any-return]
    except DBAPIError:
        return 0


def _seed(owner: Engine, pair: Pair) -> tuple[UUID, UUID, UUID, UUID]:  # noqa: F811
    review_a = add_review_item(owner, pair.a, pair.message_a)
    review_b = add_review_item(owner, pair.b, pair.message_b)
    draft_a = add_draft(owner, pair.a, review_a, pair.message_a)
    draft_b = add_draft(owner, pair.b, review_b, pair.message_b)
    return review_a, review_b, draft_a, draft_b


def test_a_tenant_sees_only_its_own_drafts(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    _, _, _, draft_b = _seed(owner_engine, pair)
    with tenant_session(app_engine, pair.a) as s:
        own = s.execute(text("select count(*) from draft_replies")).scalar_one()
        other = s.execute(
            text("select count(*) from draft_replies where id = :i"), {"i": draft_b}
        ).scalar_one()
    assert (own, other) == (1, 0)


def test_no_tenant_set_means_no_drafts(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    _seed(owner_engine, pair)
    with app_engine.connect() as c:
        assert c.execute(text("select count(*) from draft_replies")).scalar_one() == 0


def test_row_level_security_is_on_for_draft_replies(owner_engine: Engine) -> None:
    with owner_engine.connect() as c:
        enabled = c.execute(
            text("select relrowsecurity from pg_class where relname = 'draft_replies'")
        ).scalar_one()
        policies = c.execute(
            text(
                "select count(*) from pg_policies where tablename = 'draft_replies'"
                " and policyname = 'tenant_isolation'"
            )
        ).scalar_one()
    assert enabled is True
    assert policies == 1


def test_a_tenant_cannot_store_a_draft_for_another_tenant(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    review_a = add_review_item(owner_engine, pair.a, pair.message_a)
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(app_engine, pair.b) as s,
    ):
        s.execute(text(DRAFT_INSERT), {"t": pair.a, "r": review_a, "m": pair.message_a})


def test_a_draft_cannot_point_at_another_tenants_message(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    review_b = add_review_item(owner_engine, pair.b, pair.message_b)
    with pytest.raises(DBAPIError), tenant_session(app_engine, pair.b) as s:
        s.execute(text(DRAFT_INSERT), {"t": pair.b, "r": review_b, "m": pair.message_a})


def test_a_draft_cannot_name_another_tenants_review_item(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    review_a = add_review_item(owner_engine, pair.a, pair.message_a)
    with pytest.raises(DBAPIError), tenant_session(app_engine, pair.b) as s:
        s.execute(text(DRAFT_INSERT), {"t": pair.b, "r": review_a, "m": pair.message_b})


def test_a_tenant_can_store_its_own_draft(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    review_a = add_review_item(owner_engine, pair.a, pair.message_a)
    with tenant_session(app_engine, pair.a) as s:
        s.execute(text(DRAFT_INSERT), {"t": pair.a, "r": review_a, "m": pair.message_a})
    with tenant_session(app_engine, pair.a) as s:
        assert s.execute(text("select count(*) from draft_replies")).scalar_one() == 1


def test_a_tenant_cannot_update_another_tenants_draft(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    _, _, _, draft_b = _seed(owner_engine, pair)
    changed = _try_change(
        app_engine,
        pair.a,
        "update draft_replies set template_id = 'x' where id = :i",
        {"i": draft_b},
    )
    with owner_engine.connect() as c:
        template = c.execute(
            text("select template_id from draft_replies where id = :i"), {"i": draft_b}
        ).scalar_one()
    assert (changed, template) == (0, "refund_approved")


def test_a_tenant_cannot_delete_another_tenants_draft(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    _, _, _, draft_b = _seed(owner_engine, pair)
    changed = _try_change(
        app_engine, pair.a, "delete from draft_replies where id = :i", {"i": draft_b}
    )
    with owner_engine.connect() as c:
        left = c.execute(
            text("select count(*) from draft_replies where id = :i"), {"i": draft_b}
        ).scalar_one()
    assert (changed, left) == (0, 1)


def test_a_tenant_cannot_move_its_draft_to_another_tenant(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    _, _, draft_a, _ = _seed(owner_engine, pair)
    with pytest.raises(DBAPIError), tenant_session(app_engine, pair.a) as s:
        s.execute(
            text("update draft_replies set tenant_id = :b where id = :i"),
            {"b": pair.b, "i": draft_a},
        )


def test_the_app_role_can_read_and_insert_drafts_but_never_change_or_delete_them(
    app_engine: Engine,
) -> None:
    with app_engine.connect() as c:
        rights = c.execute(
            text(
                "select has_table_privilege(current_user, 'draft_replies', 'SELECT'),"
                " has_table_privilege(current_user, 'draft_replies', 'INSERT'),"
                " has_table_privilege(current_user, 'draft_replies', 'UPDATE'),"
                " has_table_privilege(current_user, 'draft_replies', 'DELETE')"
            )
        ).one()
    assert tuple(rights) == (True, True, False, False)
