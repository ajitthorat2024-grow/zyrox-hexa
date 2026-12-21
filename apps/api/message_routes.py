"""The Inbox (S3): list, counts, one message and correcting its topic or intent."""

from collections.abc import Callable
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from apps.api import schemas as s
from apps.api.deps import (
    EngineDep,
    IdentityDep,
    StoreDep,
    get_customer_cache,
    get_customer_opener,
    require_csrf,
    require_permission,
)
from zyrox import classify, inbox, review
from zyrox.auth import service
from zyrox.auth.errors import AuthError
from zyrox.common.db import tenant_session
from zyrox.compose import view as draft_view
from zyrox.customer import panel
from zyrox.customer.cache import TtlCache
from zyrox.customer.connector import CustomerConnector, SourceConfig

router = APIRouter(prefix="/api/v1", tags=["messages"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}
MAX_PAGE = 100
Corrector = Annotated[service.Identity, Depends(require_permission("messages:correct"))]
Escalator = Annotated[service.Identity, Depends(require_permission("messages:escalate"))]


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
        "ai_state": row.ai_state,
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
    needs_you: bool = False,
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
            session,
            topic=topic,
            status=status,
            q=q,
            after=after,
            limit=size + 1,
            needs_you=needs_you,
        )
    page = rows[:size]
    return s.Page[s.MessageSummary](
        items=[s.MessageSummary(**_summary(r)) for r in page],
        next_cursor=inbox.service.encode_cursor(page[-1]) if len(rows) > size else None,
    )


@router.get(
    "/topics",
    operation_id="get_topics",
    response_model=list[str],
    responses=PROBLEM,
)
def get_topics(
    engine: EngineDep, who: IdentityDep, mailbox_type: s.MailboxType = "company"
) -> list[str]:
    """A mailbox type's active topics: what a correction may choose from, even with no mail yet."""
    with tenant_session(engine, who.tenant_id) as session:
        return classify.ensure_topics(session, mailbox_type)


@router.get(
    "/messages/topic-counts",
    operation_id="get_messages_topic_counts",
    response_model=dict[str, int],
    responses=PROBLEM,
)
def get_topic_counts(
    engine: EngineDep,
    who: IdentityDep,
    range: s.Range | None = None,
    needs_you: bool = False,
    q: str | None = None,
) -> dict[str, int]:
    with tenant_session(engine, who.tenant_id) as session:
        return inbox.counts(session, range, needs_you, q)


@router.get(
    "/messages/digest",
    operation_id="get_messages_digest",
    response_model=s.Digest,
    responses=PROBLEM,
)
def get_digest(engine: EngineDep, who: IdentityDep) -> s.Digest:
    """The last day's mail by what it asks of the owner: "N emails need you today"."""
    with tenant_session(engine, who.tenant_id) as session:
        return s.Digest(**inbox.service.digest(session))


@router.get(
    "/messages/{id}",
    operation_id="get_messages_id",
    response_model=s.MessageDetail,
    responses=PROBLEM,
)
def get_message(
    id: str,
    engine: EngineDep,
    who: IdentityDep,
    store: StoreDep,
    opener: Annotated[Callable[[SourceConfig], CustomerConnector], Depends(get_customer_opener)],
    cache: Annotated[TtlCache, Depends(get_customer_cache)],
) -> s.MessageDetail:
    try:
        message_id = UUID(id)
    except ValueError:
        raise AuthError(404, "not_found", "No such message.") from None
    with tenant_session(engine, who.tenant_id) as session:
        found = inbox.detail(session, store, message_id)
        link = panel.link_info(session, message_id) if found is not None else None
    if found is None:
        raise AuthError(404, "not_found", "No such message.")
    # The database session is closed: the client's system is asked without holding it.
    # Confirmed by Ajit for the POC (any signed-in role of the tenant sees matched fields, as it
    # already sees the mail body); revisit before the first real client. Nothing is stored.
    customer = (
        s.CustomerMatch(
            **panel.build(
                who.tenant_id, message_id, link, found.row.from_email, opener, cache
            ).model_dump()
        )
        if link is not None
        else None
    )
    return s.MessageDetail(
        **_summary(found.row),
        body_text=found.body_text,
        mailbox_type="personal" if found.mailbox_type == "personal" else "company",
        attachments=[],  # attachment scanning arrives in M4
        assist=found.assist,
        classification=found.classification,
        customer=customer,
        reply=None,
        trace_id=found.trace_id,
    )


@router.get(
    "/messages/{id}/draft",
    operation_id="get_messages_id_draft",
    response_model=s.MessageDraft,
    responses=PROBLEM,
)
def get_message_draft(
    id: str,
    engine: EngineDep,
    who: IdentityDep,
    opener: Annotated[Callable[[SourceConfig], CustomerConnector], Depends(get_customer_opener)],
    cache: Annotated[TtlCache, Depends(get_customer_cache)],
) -> s.MessageDraft:
    """The draft, filled live and checked again. Read only: nothing is written or sent.

    Any signed-in role of the tenant may read it (POC, ADR-0026); revisit before the first client.
    """
    try:
        message_id = UUID(id)
    except ValueError:
        raise AuthError(404, "not_found", "No such message.") from None
    with tenant_session(engine, who.tenant_id) as session:
        stored = draft_view.read_stored(session, message_id)
    if stored is None:
        raise AuthError(404, "not_found", "No such message.")
    # The database session is closed: the client's system is asked without holding it.
    view = draft_view.build_view(
        stored, message_id, opener=opener, cache=cache, tenant_id=who.tenant_id
    )
    return s.MessageDraft(**view.model_dump())


_CORRECTION_PROBLEMS = {
    "missing": (404, "not_found", "No such message."),
    "unclassified": (409, "not_classified_yet", "This email has not been classified yet."),
    "unknown_value": (422, "unknown_value", "That is not one of the allowed values."),
    "bad_reason": (422, "reason_required", "Say why, in 1 to 500 characters."),
}


@router.post(
    "/messages/{id}/corrections",
    operation_id="post_messages_id_corrections",
    status_code=204,
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def post_correction(
    id: str, payload: s.CorrectionRequest, engine: EngineDep, who: Corrector
) -> Response:
    try:
        message_id = UUID(id)
    except ValueError:
        raise AuthError(404, "not_found", "No such message.") from None
    with tenant_session(engine, who.tenant_id) as session:
        outcome = classify.correct(
            session,
            who.tenant_id,
            who.user_id,
            message_id,
            payload.field,
            payload.new_value,
            payload.reason,
        )
    if outcome != "ok":
        raise AuthError(*_CORRECTION_PROBLEMS[outcome])
    return Response(status_code=204)


_ESCALATE_PROBLEMS = {
    "missing": (404, "not_found", "No such message."),
    "bad_reason": (422, "reason_required", "Say why, in 1 to 500 characters."),
}


@router.post(
    "/messages/{id}/escalate",
    operation_id="post_messages_id_escalate",
    status_code=204,
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def post_escalate(id: str, payload: s.ReasonRequest, engine: EngineDep, who: Escalator) -> Response:
    """Send one email to Needs approval. Repeating it, or an item that exists, changes nothing."""
    try:
        message_id = UUID(id)
    except ValueError:
        raise AuthError(404, "not_found", "No such message.") from None
    with tenant_session(engine, who.tenant_id) as session:
        outcome = review.escalate(session, who.tenant_id, who.user_id, message_id, payload.reason)
    if outcome in _ESCALATE_PROBLEMS:
        raise AuthError(*_ESCALATE_PROBLEMS[outcome])
    return Response(status_code=204)
