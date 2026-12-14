"""M5.2b: migration 0024 (review_items, draft_replies): shape, rules, retention, round trip."""

import os
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError

from scripts.migrate_roundtrip import run_migrations, throwaway_database
from tests.integration.customer_helpers import Pair, pair  # noqa: F401
from tests.integration.review_helpers import add_draft, add_review_item

REVIEW_COLUMNS = {
    "id", "tenant_id", "source_kind", "inbound_message_id", "reason_code", "reason_text",
    "status", "assigned_to", "decided_by", "decided_at", "decision_reason", "trace_id",
    "version", "created_at", "updated_at",
}  # fmt: skip
DRAFT_COLUMNS = {
    "id", "tenant_id", "review_item_id", "inbound_message_id", "template_id", "template_version",
    "body_template", "facts", "documents", "checks", "policy_version", "prompt_version", "model",
    "created_at",
}  # fmt: skip
# Customer values must never be stored (ADR-0023, ADR-0026): none of these may be a column.
FORBIDDEN = {
    "body", "edited_body", "name", "customer_name", "email", "phone", "amount", "refund_amount",
    "total", "subject", "text", "value", "values", "refund_id", "order_id",
}  # fmt: skip


def conninfo(url: URL) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def column_names(owner: Engine, table: str) -> set[str]:
    with owner.connect() as c:
        rows = c.execute(
            text("select column_name from information_schema.columns where table_name = :t"),
            {"t": table},
        ).all()
    return {r[0] for r in rows}


def test_apply_undo_apply_works_and_both_tables_come_back(owner_engine: Engine) -> None:
    try:
        with throwaway_database(prefix="roundtrip") as url:
            run_migrations(url, ("up", "down", "up"))
            with psycopg.connect(conninfo(url)) as c:
                found = c.execute(
                    "select to_regclass('public.review_items'), to_regclass('public.draft_replies')"
                ).fetchone()
            assert found is not None and all(found)
        with throwaway_database(prefix="roundtrip") as url:
            run_migrations(url, ("up", "down"))
            with psycopg.connect(conninfo(url)) as c:
                gone = c.execute(
                    "select to_regclass('public.review_items'), to_regclass('public.draft_replies')"
                ).fetchone()
            assert gone == (None, None)
    except psycopg.OperationalError as error:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip(f"no superuser access to the local server: {type(error).__name__}")


def test_review_items_has_exactly_the_planned_columns(owner_engine: Engine) -> None:
    assert column_names(owner_engine, "review_items") == REVIEW_COLUMNS


def test_draft_replies_has_exactly_the_planned_columns(owner_engine: Engine) -> None:
    assert column_names(owner_engine, "draft_replies") == DRAFT_COLUMNS


def test_no_column_can_hold_a_customer_value_or_a_mail_body(owner_engine: Engine) -> None:
    for table in ("review_items", "draft_replies"):
        assert column_names(owner_engine, table) & FORBIDDEN == set()


def test_the_draft_stores_the_wording_with_tokens_and_field_references_only(
    owner_engine: Engine,
) -> None:
    with owner_engine.connect() as c:
        kinds: dict[str, str] = dict(
            c.execute(
                text(
                    "select column_name, data_type from information_schema.columns"
                    " where table_name = 'draft_replies'"
                )
            ).all()
        )
    assert kinds["body_template"] == "text"
    assert kinds["facts"] == "jsonb"
    assert kinds["template_version"] == "integer"


def test_one_review_item_per_message(
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    add_review_item(owner_engine, pair.a, pair.message_a)
    with pytest.raises(IntegrityError):
        add_review_item(owner_engine, pair.a, pair.message_a, reason_code="no_refund_found")


def test_one_draft_per_message(
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    review = add_review_item(owner_engine, pair.a, pair.message_a)
    add_draft(owner_engine, pair.a, review, pair.message_a)
    with pytest.raises(IntegrityError):
        add_draft(owner_engine, pair.a, review, pair.message_a)


def test_a_review_item_source_kind_other_than_email_is_refused(
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    with pytest.raises(IntegrityError), owner_engine.begin() as c:
        c.execute(
            text(
                "insert into review_items (tenant_id, inbound_message_id, source_kind,"
                " reason_code, reason_text, trace_id) values (:t, :m, 'chat', 'x', 'y', 'tr')"
            ),
            {"t": pair.a, "m": pair.message_a},
        )


def test_a_status_outside_the_list_is_refused(
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    with pytest.raises(IntegrityError), owner_engine.begin() as c:
        c.execute(
            text(
                "insert into review_items (tenant_id, inbound_message_id, status, reason_code,"
                " reason_text, trace_id) values (:t, :m, 'shrugged', 'x', 'y', 'tr')"
            ),
            {"t": pair.a, "m": pair.message_a},
        )


@pytest.mark.parametrize("status", ["pending", "approved", "rejected", "expired"])
def test_the_documented_statuses_are_accepted(
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
    status: str,
) -> None:
    item = add_review_item(owner_engine, pair.a, pair.message_a)
    with owner_engine.begin() as c:
        c.execute(
            text("update review_items set status = :s where id = :i"), {"s": status, "i": item}
        )


def test_a_draft_cannot_name_a_review_item_of_another_message_tenant_pair(
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    """The composite key (tenant_id, review_item_id) must exist even for the table owner."""
    review_b = add_review_item(owner_engine, pair.b, pair.message_b)
    with pytest.raises(IntegrityError):
        add_draft(owner_engine, pair.a, review_b, pair.message_a)


def test_deleting_the_mail_deletes_its_review_item_and_draft_but_not_the_audit_trail(
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    review = add_review_item(owner_engine, pair.a, pair.message_a)
    add_draft(owner_engine, pair.a, review, pair.message_a)
    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into audit_events (tenant_id, actor_kind, action, result, subject_type,"
                " subject_id) values (:t, 'system', 'review.created', 'ok', 'inbound_message', :s)"
            ),
            {"t": pair.a, "s": str(uuid4())},
        )
        c.execute(text("delete from inbound_messages where id = :m"), {"m": pair.message_a})
    with owner_engine.connect() as c:
        items = c.execute(
            text("select count(*) from review_items where tenant_id = :t"), {"t": pair.a}
        ).scalar_one()
        drafts = c.execute(
            text("select count(*) from draft_replies where tenant_id = :t"), {"t": pair.a}
        ).scalar_one()
        audit = c.execute(
            text(
                "select count(*) from audit_events where tenant_id = :t"
                " and action = 'review.created'"
            ),
            {"t": pair.a},
        ).scalar_one()
    assert (items, drafts, audit) == (0, 0, 1)


def test_deleting_a_review_item_deletes_its_draft(
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    review = add_review_item(owner_engine, pair.a, pair.message_a)
    add_draft(owner_engine, pair.a, review, pair.message_a)
    with owner_engine.begin() as c:
        c.execute(text("delete from review_items where id = :i"), {"i": review})
    with owner_engine.connect() as c:
        assert (
            c.execute(
                text("select count(*) from draft_replies where tenant_id = :t"), {"t": pair.a}
            ).scalar_one()
            == 0
        )
