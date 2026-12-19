"""Reading the Inbox. Topic comes from the classifier (empty until a message is classified);
status stays `with_person` until automatic replies exist (M5).

Only mail that passed the spam check (state `ready`) is listed. Body text comes from the clean-text
document in S3; Postgres holds no mail text.
"""

import dataclasses
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import TextClause

from zyrox.common.storage import ObjectStore

RANGES = {"today": timedelta(days=1), "7d": timedelta(days=7), "30d": timedelta(days=30)}

# The "Needs you" filter, shared by the list and the topic counts so the chips match the rows.
NEEDS_YOU_SQL = "(not :needs_you or c.action_level = 'action_needed')"
_READY_MAIL = text("inbound_messages m left join classifications c on c.inbound_message_id = m.id")
_READY = "m.state = 'ready'"
# ADR-0020: ai_state is "waiting_for_ai" when the message is ready, not classified, and its
# classify job is waiting for a model that was unreachable. Fixed text, no values.
_LIST_COLUMNS = text(
    "m.id, m.from_name, m.from_addr, m.subject, m.received_at, m.has_attachments, c.topic,"
    " (case when c.id is null and exists (select 1 from jobs j where j.tenant_id = m.tenant_id"
    " and j.kind = 'classify' and j.status = 'pending' and j.last_error = 'LlmUnavailable'"
    " and j.payload->>'message_id' = m.id::text)"
    " then 'waiting_for_ai' else 'done' end) as ai_state"
)
_DETAIL_COLUMNS = text(
    "m.id, m.from_name, m.from_addr, m.subject, m.received_at, m.has_attachments, m.text_ref,"
    " m.trace_id, a.mailbox_type,"
    " (case when c.id is null and exists (select 1 from jobs j where j.tenant_id = m.tenant_id"
    " and j.kind = 'classify' and j.status = 'pending' and j.last_error = 'LlmUnavailable'"
    " and j.payload->>'message_id' = m.id::text)"
    " then 'waiting_for_ai' else 'done' end) as ai_state"
)
_DETAIL_MAIL = text(
    "inbound_messages m join channel_accounts a on a.id = m.channel_account_id"
    " left join classifications c on c.inbound_message_id = m.id"
)


def _needs_you(flag: bool) -> TextClause:
    return text(NEEDS_YOU_SQL).bindparams(needs_you=flag)


@dataclass(frozen=True)
class Row:
    id: UUID
    from_name: str
    from_email: str
    subject: str
    received_at: datetime
    has_attachments: bool
    topic: str = ""
    ai_state: str = "done"  # or "waiting_for_ai"


@dataclass(frozen=True)
class Detail:
    row: Row
    body_text: str
    trace_id: str
    classification: dict[str, Any] | None = None
    mailbox_type: str = "company"
    assist: dict[str, Any] | None = None


def _row(r: Any) -> Row:
    topic = getattr(r, "topic", None) or ""
    ai_state = "waiting_for_ai" if getattr(r, "ai_state", "done") == "waiting_for_ai" else "done"
    return Row(
        r.id,
        r.from_name or "",
        r.from_addr,
        r.subject,
        r.received_at,
        r.has_attachments,
        topic,
        ai_state,
    )


def encode_cursor(row: Row) -> str:
    return f"{row.received_at.astimezone(UTC):%Y%m%dT%H%M%S.%fZ}|{row.id}"


def decode_cursor(cursor: str) -> tuple[datetime, UUID] | None:
    try:
        when, _, ident = cursor.partition("|")
        parsed = datetime.strptime(when, "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=UTC)
        return parsed, UUID(ident)
    except ValueError:
        return None


_SEARCH = (
    "(cast(:q as text) is null or m.subject ilike :q or m.from_addr ilike :q"
    " or m.from_name ilike :q)"
)


def _needle(q: str | None) -> str | None:
    """The search text as an ilike pattern, with %, _ and backslash taken literally."""
    if not q:
        return None
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def list_messages(
    session: Session,
    *,
    topic: str | None,
    status: str | None,
    q: str | None,
    after: tuple[datetime, UUID] | None,
    limit: int,
    needs_you: bool = False,
) -> list[Row]:
    if status and status != "with_person":
        return []  # nothing is answered automatically before M5
    wanted = None if not topic or topic == "All" else topic
    needle = _needle(q)
    stmt = (
        select(_LIST_COLUMNS)
        .select_from(_READY_MAIL)
        .where(
            text(_READY),
            text("(cast(:topic as text) is null or c.topic = :topic)"),
            _needs_you(needs_you),
            text(_SEARCH),
            text("(cast(:ts as timestamptz) is null or (m.received_at, m.id) < (:ts, :id))"),
        )
        .order_by(text("m.received_at desc, m.id desc"))
        .limit(limit)
    )
    rows = session.execute(
        stmt,
        {
            "topic": wanted,
            "q": needle,
            "ts": None if after is None else after[0],
            "id": None if after is None else after[1],
        },
    ).all()
    return [_row(r) for r in rows]


def counts(
    session: Session, range_: str | None, needs_you: bool = False, q: str | None = None
) -> dict[str, int]:
    window = RANGES.get(range_ or "")
    since = None if window is None else datetime.now(UTC) - window
    stmt = (
        select(text("c.topic"), text("count(*) as n"))
        .select_from(_READY_MAIL)
        .where(
            text(_READY),
            text("(cast(:since as timestamptz) is null or m.received_at >= :since)"),
            _needs_you(needs_you),
            text(_SEARCH),
        )
        .group_by(text("c.topic"))
    )
    rows = session.execute(stmt, {"since": since, "q": _needle(q)}).all()
    result = {"All": sum(int(r.n) for r in rows)}
    for r in sorted(rows, key=lambda r: (-int(r.n), str(r.topic))):
        if r.topic:  # unclassified mail counts under All only
            result[str(r.topic)] = int(r.n)
    return result


def digest(session: Session) -> dict[str, int]:
    """Mail from the last day, by what it asks of the owner: the daily digest's numbers."""
    since = datetime.now(UTC) - RANGES["today"]
    rows = session.execute(
        text(
            "select c.action_level as level, count(*) as n from inbound_messages m"
            " left join classifications c on c.inbound_message_id = m.id"
            " where m.state = 'ready' and m.received_at >= :since group by c.action_level"
        ),
        {"since": since},
    ).all()
    by = {str(r.level or "unsorted"): int(r.n) for r in rows}
    return {
        "needs_you": by.get("action_needed", 0),
        "info_only": by.get("info_only", 0),
        "promotional": by.get("promotional", 0),
        "unsorted": by.get("unsorted", 0),
    }


def detail(session: Session, store: ObjectStore, message_id: UUID) -> Detail | None:
    found = (
        select(_DETAIL_COLUMNS).select_from(_DETAIL_MAIL).where(text("m.id = :id"), text(_READY))
    )
    r = session.execute(found, {"id": message_id}).one_or_none()
    if r is None:
        return None
    body = ""
    if r.text_ref:
        body = str(json.loads(store.get(r.text_ref)).get("reply", ""))
    c = session.execute(
        text(
            "select topic, intent, entities, confidence, method, needs_person, reason,"
            " action_level, agreement, runs from classifications where inbound_message_id = :id"
        ),
        {"id": message_id},
    ).one_or_none()
    classification = None
    if c is not None:
        classification = {
            "topic": c.topic,
            "intent": c.intent,
            "entities": list(c.entities),
            "confidence": float(c.confidence),
            "method": c.method,
            "needs_person": c.needs_person,
            "reason": c.reason,
            "action_level": c.action_level,
            "agreement": c.agreement,
            "runs": c.runs,
            "corrected": session.execute(
                text(
                    "select exists (select 1 from corrections"
                    " where inbound_message_id = :id and source = 'human')"
                ),
                {"id": message_id},
            ).scalar_one(),
        }
    note = session.execute(
        text(
            "select summary, why_it_matters, due_date, draft_reply from assistant_notes"
            " where inbound_message_id = :id"
        ),
        {"id": message_id},
    ).one_or_none()
    assist = None
    if note is not None:
        assist = {
            "summary": note.summary,
            "why_it_matters": note.why_it_matters,
            "due_date": note.due_date,
            "draft_reply": note.draft_reply,
        }
    row = dataclasses.replace(_row(r), topic=c.topic if c is not None else "")
    return Detail(row, body, r.trace_id, classification, str(r.mailbox_type), assist)
