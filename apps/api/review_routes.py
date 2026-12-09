"""Needs approval (S4). Only the count is real so far; the queue itself arrives with M5."""

from typing import Any

from fastapi import APIRouter

from apps.api import schemas as s
from apps.api.deps import IdentityDep

router = APIRouter(prefix="/api/v1", tags=["review-items"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}


@router.get(
    "/review-items/count",
    operation_id="get_review_items_count",
    response_model=s.PendingCount,
    responses=PROBLEM,
)
def get_review_items_count(who: IdentityDep) -> s.PendingCount:
    """Nothing can wait for approval before M5: no draft replies exist, and no mailbox may send
    (ADR-0012). When review items exist this counts the tenant's pending ones."""
    return s.PendingCount(pending=0)
