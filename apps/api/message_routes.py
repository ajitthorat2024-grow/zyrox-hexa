"""The Inbox (S3): list, counts and one message. Correcting a topic arrives in a later M4 PR."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter

from apps.api import schemas as s
from apps.api.deps import EngineDep, IdentityDep, StoreDep
from zyrox import inbox
from zyrox.auth.errors import AuthError
from zyrox.common.db import tenant_session

router = APIRouter(prefix="/api/v1", tags=["messages"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}
MAX_PAGE = 100


def _summary(row: inbox.Row) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "from_name": row.from_name,
        "from_email": row.from_email,
        "subject": row.subject,
        "received_at": row.received_at,
        "topic": row.topic,
        "status": "with_person",
        "has_attachments": row.has_attachments,
    }


@router.get(
    "/messages",
    operation_id="get_messages",
    response_model=s.Page[s.MessageSummary],
    responses=PROBLEM,
)
def get_messages(
    engine: EngineDep,
    who: IdentityDep,
    topic: str | None = None,
    status: s.MessageStatus | None = None,
    q: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> s.Page[s.MessageSummary]:
    size = max(1, min(limit or 50, MAX_PAGE))
    after = None
    if cursor:
        after = inbox.service.decode_cursor(cursor)
        if after is None:
            raise AuthError(400, "bad_cursor", "That page marker is not valid.")
    with tenant_session(engine, who.tenant_id) as session:
        rows = inbox.list_messages(
            session, topic=topic, status=status, q=q, after=after, limit=size + 1
        )
    page = rows[:size]
    return s.Page[s.MessageSummary](
        items=[s.MessageSummary(**_summary(r)) for r in page],
        next_cursor=inbox.service.encode_cursor(page[-1]) if len(rows) > size else None,
    )


@router.get(
    "/messages/topic-counts",
    operation_id="get_messages_topic_counts",
    response_model=dict[str, int],
    responses=PROBLEM,
)
def get_topic_counts(
    engine: EngineDep, who: IdentityDep, range: s.Range | None = None
) -> dict[str, int]:
    with tenant_session(engine, who.tenant_id) as session:
        return inbox.counts(session, range)


@router.get(
    "/messages/{id}",
    operation_id="get_messages_id",
    response_model=s.MessageDetail,
    responses=PROBLEM,
)
def get_message(id: str, engine: EngineDep, who: IdentityDep, store: StoreDep) -> s.MessageDetail:
    try:
        message_id = UUID(id)
    except ValueError:
        raise AuthError(404, "not_found", "No such message.") from None
    with tenant_session(engine, who.tenant_id) as session:
        found = inbox.detail(session, store, message_id)
    if found is None:
        raise AuthError(404, "not_found", "No such message.")
    return s.MessageDetail(
        **_summary(found.row),
        body_text=found.body_text,
        attachments=[],  # attachment scanning arrives in M4
        classification=found.classification,
        customer=None,
        reply=None,
        trace_id=found.trace_id,
    )
