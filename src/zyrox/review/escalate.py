"""A person sends one email to Needs approval by hand ("Send to a person").

One `review_items` row per message (the unique key makes this safe to repeat). If an item already
exists, from the AI or an earlier send, nothing changes and nothing is audited. The reason is typed
by staff: it is masked before it is stored and never put in the audit event or a log.
"""

import json
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from zyrox.guardrails.redact import redact

MAX_REASON = 500
Outcome = Literal["created", "exists", "missing", "bad_reason"]


def escalate(
    session: Session, tenant_id: UUID, user_id: UUID, message_id: UUID, reason: str
) -> Outcome:
    why = reason.strip()
    if not why or len(why) > MAX_REASON:
        return "bad_reason"
    trace_id = session.execute(
        text("select trace_id from inbound_messages where id = :m and state = 'ready'"),
        {"m": message_id},
    ).scalar_one_or_none()
    if trace_id is None:
        return "missing"
    item_id = session.execute(
        text(
            "insert into review_items (tenant_id, inbound_message_id, reason_code, reason_text,"
            " trace_id) values (:t, :m, 'sent_by_person', :r, :tr)"
            " on conflict (tenant_id, inbound_message_id) do nothing returning id"
        ),
        {
            "t": tenant_id,
            "m": message_id,
            "r": "Sent by a person: " + redact(why).text,
            "tr": trace_id,
        },
    ).scalar_one_or_none()
    if item_id is None:
        return "exists"
    session.execute(
        text(
            "insert into audit_events (tenant_id, actor_kind, actor_user_id, action, result,"
            " subject_type, subject_id, trace_id, detail) values (:t, 'user', :u,"
            " 'message.escalated', 'ok', 'message', :m, :tr, cast(:d as jsonb))"
        ),
        {
            "t": tenant_id,
            "u": user_id,
            "m": str(message_id),
            "tr": trace_id,
            "d": json.dumps({"review_item_id": str(item_id)}),
        },
    )
    return "created"
