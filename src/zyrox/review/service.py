"""Reading the review queue. Only what the list shows: no body text, no draft, no addresses of
mail that has a name. Paging follows the Inbox: a cursor of `created_at|id`, newest first."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from zyrox.inbox.service import decode_cursor

STATUSES = ("pending", "approved", "rejected", "expired")

_COLUMNS = text(
    "r.id, r.created_at, r.reason_code, r.reason_text, r.version, m.subject,"
    " coalesce(nullif(m.from_name, ''), m.from_addr) as customer_name,"
    " cast(greatest(extract(epoch from (now() - r.created_at)), 0) as bigint) as age_s"
)
_FROM = text(
    "review_items r join inbound_messages m"
    " on m.tenant_id = r.tenant_id and m.id = r.inbound_message_id"
)

__all__ = ["STATUSES", "ReviewRow", "count_pending", "decode_cursor", "encode_cursor", "list_items"]


@dataclass(frozen=True)
class ReviewRow:
    id: UUID
    created_at: datetime
    customer_name: str
    subject: str
    reason_code: str
    reason_text: str
    age_s: int
    version: int


def encode_cursor(row: ReviewRow) -> str:
    return f"{row.created_at.astimezone(UTC):%Y%m%dT%H%M%S.%fZ}|{row.id}"


def list_items(
    session: Session,
    *,
    status: str,
    after: tuple[datetime, UUID] | None,
    limit: int,
) -> list[ReviewRow]:
    stmt = (
        select(_COLUMNS)
        .select_from(_FROM)
        .where(
            text("r.status = :status"),
            text("(cast(:ts as timestamptz) is null or (r.created_at, r.id) < (:ts, :id))"),
        )
        .order_by(text("r.created_at desc, r.id desc"))
        .limit(limit)
    )
    rows = session.execute(
        stmt,
        {
            "status": status,
            "ts": None if after is None else after[0],
            "id": None if after is None else after[1],
        },
    ).all()
    return [
        ReviewRow(
            r.id,
            r.created_at,
            r.customer_name,
            r.subject,
            r.reason_code,
            r.reason_text,
            int(r.age_s),
            r.version,
        )
        for r in rows
    ]


def count_pending(session: Session) -> int:
    row = session.execute(text("select count(*) from review_items where status = 'pending'"))
    return int(row.scalar_one())
