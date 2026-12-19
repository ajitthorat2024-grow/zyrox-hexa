"""Needs approval (S4): the list and the count are real; approve, reject, assign and the detail
stay stubs until M5 sends (ADR-0012)."""

from typing import Any, Literal

from fastapi import APIRouter

from apps.api import schemas as s
from apps.api.deps import EngineDep, IdentityDep
from zyrox import review
from zyrox.auth.errors import AuthError
from zyrox.common.db import tenant_session

router = APIRouter(prefix="/api/v1", tags=["review-items"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}
MAX_PAGE = 100


@router.get(
    "/review-items",
    operation_id="get_review_items",
    response_model=s.Page[s.ReviewItem],
    responses=PROBLEM,
)
def get_review_items(
    engine: EngineDep,
    who: IdentityDep,
    status: Literal["pending", "approved", "rejected", "expired"] = "pending",
    cursor: str | None = None,
    limit: int | None = None,
) -> s.Page[s.ReviewItem]:
    size = max(1, min(limit or 50, MAX_PAGE))
    after = None
    if cursor:
        after = review.service.decode_cursor(cursor)
        if after is None:
            raise AuthError(400, "bad_cursor", "That page marker is not valid.")
    with tenant_session(engine, who.tenant_id) as session:
        rows = review.list_items(session, status=status, after=after, limit=size + 1)
    page = rows[:size]
    return s.Page[s.ReviewItem](
        items=[
            s.ReviewItem(
                id=str(r.id),
                customer_name=r.customer_name,
                channel="email",
                subject=r.subject,
                reason_code=r.reason_code,
                reason_text=r.reason_text,
                age_s=r.age_s,
                version=r.version,
            )
            for r in page
        ],
        next_cursor=review.encode_cursor(page[-1]) if len(rows) > size else None,
    )


@router.get(
    "/review-items/count",
    operation_id="get_review_items_count",
    response_model=s.PendingCount,
    responses=PROBLEM,
)
def get_review_items_count(engine: EngineDep, who: IdentityDep) -> s.PendingCount:
    """The tenant's pending review items, live."""
    with tenant_session(engine, who.tenant_id) as session:
        return s.PendingCount(pending=review.count_pending(session))
