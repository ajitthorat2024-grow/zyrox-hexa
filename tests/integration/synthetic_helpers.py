"""Helpers for the SYN1d tests: a few invented messages, labels and corrections. No mail text."""

from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from tests.integration.fast_helpers import add_message
from zyrox.synthetic.labels import Label

DOMAIN = "synthetic.example"


def label(
    key: str,
    *,
    topic: str | None = "Delivery",
    intent: str | None = "DELIVERY_ISSUE",
    split: str = "train",
    kind: str = "support",
) -> Label:
    return Label(
        key=key,
        message_id=f"<{key}@{DOMAIN}>",
        kind=kind,
        topic=topic,
        intent=intent,
        action_level="info_only",
        split=split,
    )


def add_mail(
    owner: Engine,
    tenant: UUID,
    account: UUID,
    key: str,
    *,
    classified: bool = True,
    ai_topic: str = "Delivery",
    ai_intent: str = "DELIVERY_ISSUE",
) -> UUID:
    """A ready message whose Message-ID is `<key@synthetic.example>`, optionally classified."""
    message = add_message(owner, tenant, account)
    with owner.begin() as c:
        c.execute(
            text("update inbound_messages set rfc822_message_id = :r where id = :m"),
            {"r": f"<{key}@{DOMAIN}>", "m": message},
        )
        if classified:
            c.execute(
                text(
                    "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                    " confidence, method, action_level) values (:t, :m, :topic, :intent, 0.9,"
                    " 'llm', 'info_only')"
                ),
                {"t": tenant, "m": message, "topic": ai_topic, "intent": ai_intent},
            )
    return message


def new_key() -> str:
    return f"syn-{uuid4().hex[:10]}"


def corrections_of(owner: Engine, message: UUID) -> list[tuple[str, str, str, str, object, str]]:
    """(field, old_value, new_value, source, user_id, reason) rows of one message."""
    with owner.connect() as c:
        rows = c.execute(
            text(
                "select field, old_value, new_value, source, user_id, reason from corrections"
                " where inbound_message_id = :m order by field"
            ),
            {"m": message},
        ).all()
    return [(r.field, r.old_value, r.new_value, r.source, r.user_id, r.reason) for r in rows]


def classification_of(owner: Engine, message: UUID) -> tuple[str, str, float]:
    with owner.connect() as c:
        r = c.execute(
            text(
                "select topic, intent, confidence from classifications"
                " where inbound_message_id = :m"
            ),
            {"m": message},
        ).one()
    return str(r.topic), str(r.intent), float(r.confidence)


def insert_correction(
    owner: Engine,
    tenant: UUID,
    message: UUID,
    *,
    source: str,
    user: UUID | None,
    new_value: str = "Delivery",
    old_value: str = "Delivery",
    field: str = "topic",
    when: str = "now()",
) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into corrections (tenant_id, inbound_message_id, user_id, field,"  # noqa: S608 (fixed test SQL)
                " old_value, new_value, reason, source, created_at) values (:t, :m, :u, :f, :o,"
                " :n, 'invented reason', :s, " + when + ")"
            ),
            {
                "t": tenant,
                "m": message,
                "u": user,
                "f": field,
                "o": old_value,
                "n": new_value,
                "s": source,
            },
        )
