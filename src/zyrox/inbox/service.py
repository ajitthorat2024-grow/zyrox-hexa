"""Reading the Inbox. Until the classifier exists (M4) topic is empty and status is `with_person`.

Only mail that passed the spam check (state `ready`) is listed. Body text comes from the clean-text
document in S3; Postgres holds no mail text.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from zyrox.common.storage import ObjectStore

RANGES = {"today": timedelta(days=1), "7d": timedelta(days=7), "30d": timedelta(days=30)}


@dataclass(frozen=True)
class Row:
    id: UUID
    from_name: str
    from_email: str
    subject: str
    received_at: datetime
    has_attachments: bool


@dataclass(frozen=True)
class Detail:
    row: Row
    body_text: str
    trace_id: str


def _row(r: Any) -> Row:
    return Row(r.id, r.from_name or "", r.from_addr, r.subject, r.received_at, r.has_attachments)


def encode_cursor(row: Row) -> str:
    return f"{row.received_at.astimezone(UTC):%Y%m%dT%H%M%S.%fZ}|{row.id}"


def decode_cursor(cursor: str) -> tuple[datetime, UUID] | None:
    try:
        when, _, ident = cursor.partition("|")
        parsed = datetime.strptime(when, "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=UTC)
        return parsed, UUID(ident)
    except ValueError:
        return None


def list_messages(
    session: Session,
    *,
    topic: str | None,
    status: str | None,
    q: str | None,
    after: tuple[datetime, UUID] | None,
    limit: int,
) -> list[Row]:
    if (topic and topic != "All") or (status and status != "with_person"):
        return []  # nothing is classified or answered before M4
    needle = (
        None
        if not q
        else "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    )
    rows = session.execute(
        text(
            "select id, from_name, from_addr, subject, received_at, has_attachments"
            " from inbound_messages where state = 'ready'"
            " and (cast(:q as text) is null or subject ilike :q or from_addr ilike :q"
            "   or from_name ilike :q)"
            " and (cast(:ts as timestamptz) is null or (received_at, id) < (:ts, :id))"
            " order by received_at desc, id desc limit :limit"
        ),
        {
            "q": needle,
            "ts": None if after is None else after[0],
            "id": None if after is None else after[1],
            "limit": limit,
        },
    ).all()
    return [_row(r) for r in rows]


def counts(session: Session, range_: str | None) -> dict[str, int]:
    window = RANGES.get(range_ or "")
    since = None if window is None else datetime.now(UTC) - window
    total = session.execute(
        text(
            "select count(*) from inbound_messages where state = 'ready'"
            " and (cast(:since as timestamptz) is null or received_at >= :since)"
        ),
        {"since": since},
    ).scalar_one()
    return {"All": int(total)}


def detail(session: Session, store: ObjectStore, message_id: UUID) -> Detail | None:
    r = session.execute(
        text(
            "select id, from_name, from_addr, subject, received_at, has_attachments, text_ref,"
            " trace_id from inbound_messages where id = :id and state = 'ready'"
        ),
        {"id": message_id},
    ).one_or_none()
    if r is None:
        return None
    body = ""
    if r.text_ref:
        body = str(json.loads(store.get(r.text_ref)).get("reply", ""))
    return Detail(_row(r), body, r.trace_id)
