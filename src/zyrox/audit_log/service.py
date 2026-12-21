"""Read the append-only `audit_events` table for the Audit screen, and export it as CSV.

Ids and codes only. Channel, customer, topic, manifest and policy version are read from a short
whitelist of `detail` keys (`channel`, `customer_ref`, `topic`, `manifest_id`, `policy_version`);
nothing else in `detail` is ever read, and no mail table is joined. The list shows decision events
only (one mapping, `_DECISIONS` below); the export is the full ledger. Paging is keyset on
`(at, id)`. The export streams through a server-side cursor in chunks, so memory stays bounded.
"""

import base64
import binascii
import csv
import io
import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from zyrox.common.db import tenant_session

MAX_ROWS = 100_000
MAX_DAYS = 31
CHUNK_ROWS = 1000
IST = timezone(timedelta(hours=5, minutes=30))

RESULT_TEXT = {
    "auto_replied": "Auto-replied",
    "approved": "Approved by a person",
    "blocked": "Blocked",
}
HEADER = (
    "event_id",
    "time_utc",
    "time_ist",
    "channel",
    "customer_ref",
    "topic",
    "result",
    "actor_kind",
    "actor_id",
    "subject_type",
    "subject_id",
    "trace_id",
    "manifest_id",
    "policy_version",
)
_FORMULA_STARTERS = ("=", "+", "-", "@", "\t", "\r")

# The one mapping from stored events to what the screen shows. `result_d` is null for an event
# that is not a decision (it is then in the export only); `channel_d` falls back to the subject.
# The query text is written out whole (never built from pieces); every value is a bound parameter.
_SELECT = text(
    """with e as (select id, at, actor_kind, actor_user_id, action, result, subject_type,
 subject_id, trace_id,
 case when detail->>'channel' in ('email', 'chat') then detail->>'channel'
      when subject_type = 'inbound_message' then 'email'
      when subject_type = 'conversation' then 'chat' end as channel_d,
 case when action in ('compose.decided', 'send.blocked', 'review.approved', 'message.classified')
           and (action = 'send.blocked' or result = 'blocked') then 'blocked'
      when action = 'compose.decided' and detail->>'mode' = 'auto_send' then 'auto_replied'
      when action = 'review.approved' then 'approved' end as result_d,
 detail->>'customer_ref' as customer_ref, detail->>'topic' as topic,
 detail->>'manifest_id' as manifest_id, detail->>'policy_version' as policy_version
 from audit_events)
select id, at, actor_kind, actor_user_id, result, subject_type, subject_id, trace_id,
 channel_d, result_d, customer_ref, topic, manifest_id, policy_version from e
where (cast(:s as timestamptz) is null or at >= cast(:s as timestamptz))
 and (cast(:x as timestamptz) is null or at < cast(:x as timestamptz))
 and (cast(:c as text) is null or channel_d = cast(:c as text))
 and (cast(:r as text) is null or result_d = cast(:r as text))
 and (cast(:q as text) is null or trace_id = cast(:q as text)
      or customer_ref = cast(:q as text))
 and (not cast(:listed as boolean) or (result_d is not null and channel_d is not null))
 and (cast(:m as bigint) is null or id <= cast(:m as bigint))
 and (cast(:ka as timestamptz) is null
      or (at, id) < (cast(:ka as timestamptz), cast(:ki as bigint)))
order by at desc, id desc limit cast(:n as bigint)"""
)
_COUNT = text(
    """with e as (select id, at, actor_kind, actor_user_id, action, result, subject_type,
 subject_id, trace_id,
 case when detail->>'channel' in ('email', 'chat') then detail->>'channel'
      when subject_type = 'inbound_message' then 'email'
      when subject_type = 'conversation' then 'chat' end as channel_d,
 case when action in ('compose.decided', 'send.blocked', 'review.approved', 'message.classified')
           and (action = 'send.blocked' or result = 'blocked') then 'blocked'
      when action = 'compose.decided' and detail->>'mode' = 'auto_send' then 'auto_replied'
      when action = 'review.approved' then 'approved' end as result_d,
 detail->>'customer_ref' as customer_ref, detail->>'topic' as topic,
 detail->>'manifest_id' as manifest_id, detail->>'policy_version' as policy_version
 from audit_events)
select (select count(*) from (select 1 from e
where (cast(:s as timestamptz) is null or at >= cast(:s as timestamptz))
 and (cast(:x as timestamptz) is null or at < cast(:x as timestamptz))
 and (cast(:c as text) is null or channel_d = cast(:c as text))
 and (cast(:r as text) is null or result_d = cast(:r as text))
 and (cast(:q as text) is null or trace_id = cast(:q as text)
      or customer_ref = cast(:q as text))
 and (not cast(:listed as boolean) or (result_d is not null and channel_d is not null))
 and (cast(:m as bigint) is null or id <= cast(:m as bigint))
 limit :cap) c) as n, (select coalesce(max(id), 0) from audit_events) as max_id"""
)
_AUDIT = text(
    "insert into audit_events (tenant_id, actor_kind, actor_user_id, action, result,"
    " subject_type, subject_id, trace_id, detail)"
    " values (:t, 'user', :u, 'audit.exported', 'ok', 'audit_export', :tr, :tr,"
    " cast(:d as jsonb))"
)


@dataclass(frozen=True)
class Filters:
    channel: str | None
    result: str | None
    start_utc: datetime | None
    end_utc: datetime | None  # exclusive
    q: str | None


@dataclass(frozen=True)
class EventRow:
    id: int
    at: datetime
    channel: str
    customer: str
    topic: str
    result: str
    trace_id: str


def ist_range(
    from_date: date | None, to_date: date | None
) -> tuple[datetime | None, datetime | None]:
    """The IST days `from_date`..`to_date` (inclusive) as UTC bounds, the end exclusive."""
    start = datetime.combine(from_date, time.min, tzinfo=IST).astimezone(UTC) if from_date else None
    end = (
        datetime.combine(to_date + timedelta(days=1), time.min, tzinfo=IST).astimezone(UTC)
        if to_date
        else None
    )
    return start, end


def escape_cell(value: str) -> str:
    """Stop a spreadsheet from running a cell as a formula."""
    return "'" + value if value.startswith(_FORMULA_STARTERS) else value


def encode_cursor(row: EventRow) -> str:
    return base64.urlsafe_b64encode(f"{row.at.isoformat()}|{row.id}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, int] | None:
    """The `(at, id)` a cursor stands for, or None if it is not one of ours."""
    try:
        raw = base64.b64decode(cursor.encode(), altchars=b"-_", validate=True).decode()
        stamp, sep, ident = raw.partition("|")
        if not sep or not ident.isascii() or not ident.isdigit() or len(ident) > 18:
            return None
        at = datetime.fromisoformat(stamp)
    except (ValueError, binascii.Error):  # UnicodeDecodeError is a ValueError
        return None
    return (at, int(ident)) if at.tzinfo is not None else None


def _params(filters: Filters, listed: bool, max_id: int | None) -> dict[str, Any]:
    return {
        "s": filters.start_utc,
        "x": filters.end_utc,
        "c": filters.channel,
        "r": filters.result,
        "q": filters.q,
        "listed": listed,
        "m": max_id,
    }


def list_events(
    session: Session, filters: Filters, after: tuple[datetime, int] | None, limit: int
) -> list[EventRow]:
    """Decision events, newest first (RLS keeps it to one tenant)."""
    ka, ki = after if after else (None, None)
    rows = session.execute(
        _SELECT, {**_params(filters, True, None), "ka": ka, "ki": ki, "n": limit}
    ).all()
    return [
        EventRow(
            r.id,
            r.at,
            r.channel_d,
            r.customer_ref or "",
            r.topic or "",
            r.result_d,
            r.trace_id or "",
        )
        for r in rows
    ]


def count_events(session: Session, filters: Filters) -> tuple[int, int]:
    """`(matching rows capped at MAX_ROWS + 1, highest event id of the tenant)`."""
    row = session.execute(_COUNT, {**_params(filters, False, None), "cap": MAX_ROWS + 1}).one()
    return int(row.n), int(row.max_id)


def record_export(
    session: Session,
    tenant_id: UUID,
    user_id: UUID,
    filters: Filters,
    from_date: date,
    to_date: date,
    row_count: int,
    max_id: int,
    trace_id: str,
) -> None:
    """The export is itself audited. The text of `q` is never stored, only whether it was used."""
    detail = {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "channel": filters.channel,
        "result": filters.result,
        "q_used": filters.q is not None,
        "row_count": row_count,
        "max_event_id": max_id,
    }
    session.execute(_AUDIT, {"t": tenant_id, "u": user_id, "tr": trace_id, "d": json.dumps(detail)})


def _lines(rows: list[list[str]]) -> str:
    out = io.StringIO()
    csv.writer(out).writerows([[escape_cell(cell) for cell in row] for row in rows])
    return out.getvalue()


def stream_csv(engine: Engine, tenant_id: UUID, filters: Filters, max_id: int) -> Iterator[str]:
    """The header first, then the rows in chunks from a server-side cursor, `id <= max_id`."""
    yield _lines([list(HEADER)])
    with tenant_session(engine, tenant_id) as session:
        result = session.execute(
            _SELECT,
            {**_params(filters, False, max_id), "ka": None, "ki": None, "n": None},
            execution_options={"stream_results": True, "yield_per": CHUNK_ROWS},
        )
        for chunk in result.partitions(CHUNK_ROWS):
            yield _lines(
                [
                    [
                        str(r.id),
                        r.at.astimezone(UTC).isoformat(),
                        r.at.astimezone(IST).isoformat(),
                        r.channel_d or "",
                        r.customer_ref or "",
                        r.topic or "",
                        r.result,
                        r.actor_kind,
                        str(r.actor_user_id) if r.actor_user_id else "",
                        r.subject_type or "",
                        r.subject_id or "",
                        r.trace_id or "",
                        r.manifest_id or "",
                        r.policy_version or "",
                    ]
                    for r in chunk
                ]
            )
