"""Audit log: the list and the CSV export (admin and supervisor only).

Ids and codes only, never mail text or a person's name. The export is itself audited: the
`audit.exported` row is written and committed before the file is streamed. See `zyrox.audit_log`.
"""

from datetime import date
from typing import Annotated, Any, cast
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import StreamingResponse

from apps.api import schemas as s
from apps.api.deps import EngineDep, require_permission
from zyrox.audit_log import service
from zyrox.auth import service as auth
from zyrox.auth.errors import AuthError
from zyrox.common.db import tenant_session

router = APIRouter(prefix="/api/v1", tags=["audit"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}
MAX_PAGE = 100
Reader = Annotated[auth.Identity, Depends(require_permission("audit:read"))]
Exporter = Annotated[auth.Identity, Depends(require_permission("audit:export"))]
Q = Annotated[str | None, Query(max_length=100)]
FromDate = Annotated[date | None, Query(alias="from")]
ToDate = Annotated[date | None, Query(alias="to")]


def _check_range(start: date | None, end: date | None) -> None:
    if start is not None and end is not None and start > end:
        raise AuthError(422, "bad_range", "The start date is after the end date.")


def _event(row: service.EventRow) -> s.AuditEvent:
    return s.AuditEvent(
        id=str(row.id),
        at=row.at,
        channel=cast(s.Channel, row.channel),
        customer=row.customer,
        topic=row.topic,
        result=cast(s.AuditResult, row.result),
        result_text=service.RESULT_TEXT[row.result],
        trace_id=row.trace_id,
    )


@router.get(
    "/audit-events",
    operation_id="get_audit_events",
    response_model=s.Page[s.AuditEvent],
    responses=PROBLEM,
)
def get_audit_events(
    engine: EngineDep,
    who: Reader,
    response: Response,
    channel: s.Channel | None = None,
    result: s.AuditResult | None = None,
    from_date: FromDate = None,
    to_date: ToDate = None,
    q: Q = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> s.Page[s.AuditEvent]:
    _check_range(from_date, to_date)
    size = max(1, min(limit if limit is not None else 50, MAX_PAGE))
    after = None
    if cursor:
        after = service.decode_cursor(cursor)
        if after is None:
            raise AuthError(400, "bad_cursor", "That page marker is not valid.")
    start, end = service.ist_range(from_date, to_date)
    filters = service.Filters(channel=channel, result=result, start_utc=start, end_utc=end, q=q)
    with tenant_session(engine, who.tenant_id) as session:
        rows = service.list_events(session, filters, after, size + 1)
    response.headers["X-Trace-Id"] = uuid4().hex
    page = rows[:size]
    return s.Page[s.AuditEvent](
        items=[_event(r) for r in page],
        next_cursor=service.encode_cursor(page[-1]) if len(rows) > size else None,
    )


@router.get(
    "/audit-events/export.csv",
    operation_id="get_audit_events_export_csv",
    response_model=None,
    responses={**PROBLEM, 200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def get_audit_events_export_csv(
    engine: EngineDep,
    who: Exporter,
    from_date: Annotated[date, Query(alias="from")],
    to_date: Annotated[date, Query(alias="to")],
    channel: s.Channel | None = None,
    result: s.AuditResult | None = None,
    q: Q = None,
) -> StreamingResponse:
    _check_range(from_date, to_date)
    if (to_date - from_date).days + 1 > service.MAX_DAYS:
        raise AuthError(422, "range_too_long", f"Choose {service.MAX_DAYS} days or fewer.")
    start, end = service.ist_range(from_date, to_date)
    filters = service.Filters(channel=channel, result=result, start_utc=start, end_utc=end, q=q)
    trace_id = uuid4().hex
    with tenant_session(engine, who.tenant_id) as session:
        count, max_id = service.count_events(session, filters)
        if count > service.MAX_ROWS:
            raise AuthError(422, "too_many_rows", "Too many records. Narrow the filters.")
        service.record_export(
            session,
            who.tenant_id,
            who.user_id,
            filters,
            from_date,
            to_date,
            count,
            max_id,
            trace_id,
        )
    return StreamingResponse(
        service.stream_csv(engine, who.tenant_id, filters, max_id),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="audit-{from_date}-{to_date}.csv"',
            "Cache-Control": "no-store",
            "X-Trace-Id": trace_id,
        },
    )
