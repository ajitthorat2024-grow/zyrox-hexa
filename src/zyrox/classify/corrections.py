"""A person corrects the AI's topic or intent (ADR-0014).

The classification changes at once, a `corrections` row records who changed what and why, and an
audit event is written. The example bank is those rows: it holds labels and ids only, never mail
text, and cascades away with the message at retention time. The reason is typed by staff and stays
in the `corrections` row; the audit event never carries it.
"""

import json
from datetime import timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from zyrox.classify.topics import ensure_topics, intents_for
from zyrox.guardrails.redact import redact
from zyrox.queue import enqueue

MAX_REASON = 500
Outcome = Literal["ok", "missing", "unclassified", "unknown_value", "bad_reason"]
# The column is chosen from this fixed map, never from the request.
_UPDATE = {
    "topic": "update classifications set topic = :v where inbound_message_id = :m",
    "intent": "update classifications set intent = :v where inbound_message_id = :m",
}


def correct(
    session: Session,
    tenant_id: UUID,
    user_id: UUID,
    message_id: UUID,
    field: Literal["topic", "intent"],
    new_value: str,
    reason: str,
) -> Outcome:
    why = reason.strip()
    if len(why) > MAX_REASON:
        return "bad_reason"
    mailbox = session.execute(
        text(
            "select a.mailbox_type from inbound_messages m join channel_accounts a"
            " on a.id = m.channel_account_id where m.id = :m and m.state = 'ready'"
        ),
        {"m": message_id},
    ).scalar_one_or_none()
    if mailbox is None:
        return "missing"
    current = session.execute(
        text("select topic, intent from classifications where inbound_message_id = :m for update"),
        {"m": message_id},
    ).one_or_none()
    if current is None:
        return "unclassified"
    allowed = (
        ensure_topics(session, str(mailbox))
        if field == "topic"
        else list(intents_for(str(mailbox)))
    )
    if new_value not in allowed:
        return "unknown_value"
    old_value = str(current.topic if field == "topic" else current.intent)
    confirming = new_value == old_value  # "the AI was right": kept as a label, no reason needed
    if not why:
        if not confirming:
            return "bad_reason"
        why = "Confirmed"
    if not confirming:
        session.execute(text(_UPDATE[field]), {"v": new_value, "m": message_id})
    session.execute(
        text(
            "insert into corrections (tenant_id, inbound_message_id, user_id, field, old_value,"
            " new_value, reason) values (:t, :m, :u, :f, :o, :n, :r)"
        ),
        {
            "t": tenant_id,
            "m": message_id,
            "u": user_id,
            "f": field,
            "o": old_value,
            "n": new_value,
            "r": redact(why).text,
        },
    )
    session.execute(
        text(
            "insert into audit_events (tenant_id, actor_kind, actor_user_id, action, result,"
            " subject_type, subject_id, detail) values (:t, 'user', :u, :a, 'ok',"
            " 'inbound_message', :m, cast(:d as jsonb))"
        ),
        {
            "t": tenant_id,
            "u": user_id,
            "m": str(message_id),
            "a": "message.confirmed" if confirming else "message.corrected",
            "d": json.dumps({"field": field, "from": old_value, "to": new_value}),
        },
    )
    if field == "topic":  # labels retrain the fast model; one pending job per mailbox type
        enqueue(
            session,
            "train_fast_tier",
            {"mailbox_type": str(mailbox)},
            dedupe_key=str(mailbox),
            delay=timedelta(minutes=10),
        )
    return "ok"


def examples(session: Session, limit: int = 20) -> list[tuple[UUID, str, str]]:
    """The tenant's newest corrected messages as (message id, field, corrected value).

    Labels only. Whoever uses an example fetches the mail text itself, so it is still subject to
    retention. Later PRs feed these to the fast ML tier and to few-shot prompts.
    """
    rows = session.execute(
        text(
            "select distinct on (inbound_message_id, field) inbound_message_id, field, new_value,"
            " created_at from corrections where source = 'human'"
            " order by inbound_message_id, field, created_at desc"
        )
    ).all()
    newest = sorted(rows, key=lambda r: r.created_at, reverse=True)[:limit]
    return [(r.inbound_message_id, str(r.field), str(r.new_value)) for r in newest]
