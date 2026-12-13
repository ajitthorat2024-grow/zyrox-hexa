"""Seeding helpers for the action-level backfill tests (CLS-FIX-b). Invented ids only."""

from uuid import UUID

from sqlalchemy import Engine, text

from tests.integration.fast_helpers import add_message

RULE_REASON = "Matched a known phrase"


def add_rule_row(
    owner: Engine,
    tenant: UUID,
    account: UUID,
    *,
    method: str = "rule",
    level: str | None = None,
    needs_person: bool = False,
    reason: str = RULE_REASON,
    topic: str = "Refunds",
    intent: str = "REFUND_STATUS",
    confidence: float = 0.9,
) -> UUID:
    message = add_message(owner, tenant, account)
    with owner.begin() as c:
        c.execute(
            text(
                "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                " confidence, method, needs_person, reason, flags, action_level) values"
                " (:t, :m, :topic, :intent, :conf, :method, :np, :r, '[]'::jsonb, :lvl)"
            ),
            {
                "t": tenant,
                "m": message,
                "topic": topic,
                "intent": intent,
                "conf": confidence,
                "method": method,
                "np": needs_person,
                "r": reason,
                "lvl": level,
            },
        )
    return message


def snapshot(owner: Engine, message: UUID) -> tuple[object, ...]:
    """Everything stored about one classification except the action level."""
    with owner.connect() as c:
        r = c.execute(
            text(
                "select topic, intent, confidence, method, needs_person, reason, flags"
                " from classifications where inbound_message_id = :m"
            ),
            {"m": message},
        ).one()
    return tuple(r)


def level_of(owner: Engine, message: UUID) -> str | None:
    with owner.connect() as c:
        value = c.execute(
            text("select action_level from classifications where inbound_message_id = :m"),
            {"m": message},
        ).scalar_one()
    return None if value is None else str(value)


def backfill_events(owner: Engine, tenant: UUID) -> list[tuple[str, str, dict[str, object]]]:
    with owner.connect() as c:
        rows = c.execute(
            text(
                "select action, result, detail from audit_events where tenant_id = :t"
                " and action like 'classification.backfill%' order by id"
            ),
            {"t": tenant},
        ).all()
    return [(r.action, r.result, r.detail) for r in rows]


def clean_backfill(owner: Engine, tenants: list[UUID]) -> None:
    with owner.begin() as c:
        for tenant in tenants:
            for table in (
                "corrections",
                "classifications",
                "inbound_messages",
                "channel_accounts",
            ):
                c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": tenant})  # noqa: S608
