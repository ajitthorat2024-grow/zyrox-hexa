"""Seeding helpers for the review_items and draft_replies tests (M5.2b). Invented values only."""

from uuid import UUID

from sqlalchemy import Engine, text


def add_review_item(
    owner: Engine,
    tenant: UUID,
    message: UUID,
    *,
    reason_code: str = "refund_overdue",
    reason_text: str = "The refund date has passed, so a person checks it.",
) -> UUID:
    with owner.begin() as c:
        return c.execute(  # type: ignore[no-any-return]  # SQLAlchemy result is untyped
            text(
                "insert into review_items (tenant_id, inbound_message_id, reason_code,"
                " reason_text, trace_id) values (:t, :m, :c, :x, 'trace-test') returning id"
            ),
            {"t": tenant, "m": message, "c": reason_code, "x": reason_text},
        ).scalar_one()


def add_draft(owner: Engine, tenant: UUID, review: UUID, message: UUID) -> UUID:
    with owner.begin() as c:
        return c.execute(  # type: ignore[no-any-return]  # SQLAlchemy result is untyped
            text(
                "insert into draft_replies (tenant_id, review_item_id, inbound_message_id,"
                " template_id, template_version, body_template, policy_version)"
                " values (:t, :r, :m, 'refund_approved', 1, 'Hello {{customer_name}},', 1)"
                " returning id"
            ),
            {"t": tenant, "r": review, "m": message},
        ).scalar_one()


REVIEW_INSERT = (
    "insert into review_items (tenant_id, inbound_message_id, reason_code, reason_text, trace_id)"
    " values (:t, :m, 'refund_overdue', 'A person checks it.', 'trace-test')"
)
DRAFT_INSERT = (
    "insert into draft_replies (tenant_id, review_item_id, inbound_message_id, template_id,"
    " template_version, body_template, policy_version)"
    " values (:t, :r, :m, 'refund_approved', 1, 'Hello {{customer_name}},', 1)"
)
