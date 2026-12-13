"""Seeding helpers for the --prompt-affected --wrong-only tests (CLS-FIX-c). Invented data only."""

from uuid import UUID

from sqlalchemy import Connection, Engine, text

from tests.integration.fast_helpers import add_message


def add_classified(
    owner: Engine,
    tenant: UUID,
    account: UUID,
    *,
    topic: str,
    label: str | None,
    method: str = "llm",
    label_source: str = "synthetic",
    state: str = "ready",
) -> UUID:
    """A message with a stored classification and (optionally) a topic label from a source."""
    message = add_message(owner, tenant, account)
    with owner.begin() as c:
        if state != "ready":
            c.execute(
                text("update inbound_messages set state = :s where id = :m"),
                {"s": state, "m": message},
            )
        c.execute(
            text(
                "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                " confidence, method, needs_person, reason, flags) values (:t, :m, :topic,"
                " 'OTHER', 0.8, :method, false, 'invented reason', '[]'::jsonb)"
            ),
            {"t": tenant, "m": message, "topic": topic, "method": method},
        )
        if label is not None:
            c.execute(
                text(
                    "insert into corrections (tenant_id, inbound_message_id, user_id, field,"
                    " old_value, new_value, reason, source) values (:t, :m, :u, 'topic', :o,"
                    " :n, 'invented reason', :s)"
                ),
                {
                    "t": tenant,
                    "m": message,
                    "u": _user(c, tenant) if label_source == "human" else None,
                    "o": topic,
                    "n": label,
                    "s": label_source,
                },
            )
    return message


def add_label(
    owner: Engine, tenant: UUID, message: UUID, *, new_value: str, source: str, user: UUID | None
) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into corrections (tenant_id, inbound_message_id, user_id, field,"
                " old_value, new_value, reason, source) values (:t, :m, :u, 'topic', 'Other',"
                " :n, 'invented reason', :s)"
            ),
            {"t": tenant, "m": message, "u": user, "n": new_value, "s": source},
        )


def topic_of(owner: Engine, message: UUID) -> str | None:
    with owner.connect() as c:
        row = c.execute(
            text("select topic from classifications where inbound_message_id = :m"),
            {"m": message},
        ).first()
    return None if row is None else str(row[0])


def _user(connection: Connection, tenant: UUID) -> UUID:
    return UUID(
        str(
            connection.execute(
                text("select id from users where tenant_id = :t limit 1"), {"t": tenant}
            ).scalar_one()
        )
    )
