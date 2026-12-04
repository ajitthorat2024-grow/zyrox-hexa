"""Spam and auto-mail (S5): the list, the counters, release and block-sender (ADR-0007)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response

from apps.api import schemas as s
from apps.api.deps import EngineDep, require_csrf, require_permission
from zyrox import spam
from zyrox.auth import service
from zyrox.auth.errors import AuthError
from zyrox.common.db import tenant_session

router = APIRouter(prefix="/api/v1", tags=["spam"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}

Reader = Annotated[service.Identity, Depends(require_permission("spam:read"))]
Releaser = Annotated[service.Identity, Depends(require_permission("spam:release"))]
Blocker = Annotated[service.Identity, Depends(require_permission("spam:block"))]

MAX_PAGE = 100


def _id(value: str) -> int:
    try:
        return int(value)
    except ValueError:
        raise AuthError(404, "not_found", "No such item.") from None


@router.get("/spam", operation_id="get_spam", response_model=s.Page[s.SpamItem], responses=PROBLEM)
def get_spam(
    engine: EngineDep,
    who: Reader,
    reason: s.SpamReason | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> s.Page[s.SpamItem]:
    size = max(1, min(limit or 50, MAX_PAGE))
    with tenant_session(engine, who.tenant_id) as session:
        rows = spam.list_spam(session, reason, size + 1, None if cursor is None else _id(cursor))
    page = rows[:size]
    return s.Page[s.SpamItem](
        items=[
            s.SpamItem(
                id=str(r.id),
                from_email=r.from_email,
                subject=r.subject,
                reason=r.reason,
                score=r.score,
                received_at=r.received_at,
                trace_id=r.trace_id,
            )
            for r in page
        ],
        next_cursor=str(page[-1].id) if len(rows) > size else None,
    )


@router.get(
    "/spam/stats", operation_id="get_spam_stats", response_model=s.SpamStats, responses=PROBLEM
)
def get_spam_stats(engine: EngineDep, who: Reader) -> s.SpamStats:
    with tenant_session(engine, who.tenant_id) as session:
        stopped, released, viruses = spam.stats(session)
    return s.SpamStats(stopped_today=stopped, released_7d=released, viruses_today=viruses)


@router.post(
    "/spam/{id}/release",
    operation_id="post_spam_id_release",
    status_code=204,
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def post_release(id: str, engine: EngineDep, who: Releaser) -> Response:
    with tenant_session(engine, who.tenant_id) as session:
        outcome = spam.release(session, _id(id), who.tenant_id, who.user_id)
    if outcome == "missing":
        raise AuthError(404, "not_found", "No such item.")
    if outcome == "virus":
        raise AuthError(409, "virus_cannot_be_released", "Mail with a virus cannot be released.")
    return Response(status_code=204)  # "already" is fine too: clicking twice queues nothing


@router.post(
    "/spam/{id}/block-sender",
    operation_id="post_spam_id_block_sender",
    status_code=204,
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def post_block_sender(
    id: str, payload: s.BlockSenderRequest, engine: EngineDep, who: Blocker
) -> Response:
    with tenant_session(engine, who.tenant_id) as session:
        pattern = spam.block_sender(session, _id(id), payload.scope, who.tenant_id, who.user_id)
    if pattern is None:
        raise AuthError(404, "not_found", "No such item.")
    return Response(status_code=204)
