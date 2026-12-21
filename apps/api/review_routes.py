"""Needs approval (S4): the list, the count and the detail are real (read only); approve, reject
and assign stay stubs until M5 sends (ADR-0012)."""

from collections.abc import Callable
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends

from apps.api import schemas as s
from apps.api.deps import (
    EngineDep,
    IdentityDep,
    StoreDep,
    get_customer_cache,
    get_customer_opener,
)
from zyrox import inbox, review
from zyrox.auth.errors import AuthError
from zyrox.common.db import tenant_session
from zyrox.compose import view as draft_view
from zyrox.customer.cache import TtlCache
from zyrox.customer.connector import CustomerConnector, SourceConfig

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


def _documents(stored: list[dict[str, Any]]) -> list[s.QuotedDocument]:
    """Ids and labels only: entries without a string doc, version and section are dropped."""
    return [
        s.QuotedDocument(doc=d["doc"], version=d["version"], section=d["section"])
        for d in stored
        if isinstance(d, dict)
        and all(isinstance(d.get(k), str) for k in ("doc", "version", "section"))
    ]


@router.get(
    "/review-items/{id}",
    operation_id="get_review_items_id",
    response_model=s.ReviewItemDetail,
    responses=PROBLEM,
)
def get_review_item(
    id: str,
    engine: EngineDep,
    who: IdentityDep,
    store: StoreDep,
    opener: Annotated[Callable[[SourceConfig], CustomerConnector], Depends(get_customer_opener)],
    cache: Annotated[TtlCache, Depends(get_customer_cache)],
) -> s.ReviewItemDetail:
    """One item: the message, the draft filled live from the record, facts and checks. Read only.

    Any signed-in role of the tenant may read it (POC, ADR-0026); any review status is readable.
    """
    missing = AuthError(404, "not_found", "No such item.")
    try:
        review_id = UUID(id)
    except ValueError:
        raise missing from None
    with tenant_session(engine, who.tenant_id) as session:
        head = review.get_head(session, review_id)
        found = inbox.detail(session, store, head.message_id) if head is not None else None
        stored = draft_view.read_stored(session, head.message_id) if head is not None else None
    if head is None or found is None or stored is None:
        raise missing
    # The database session is closed: the client's system is asked without holding it.
    view = draft_view.build_view(
        stored, head.message_id, opener=opener, cache=cache, tenant_id=who.tenant_id
    )
    row = head.row
    return s.ReviewItemDetail(
        id=str(row.id),
        customer_name=row.customer_name,
        channel="email",
        subject=row.subject,
        reason_code=row.reason_code,
        reason_text=row.reason_text,
        age_s=row.age_s,
        version=row.version,
        confidence=view.confidence,
        trace_id=head.trace_id,
        message=s.ReviewMessage(from_email=found.row.from_email, body_text=found.body_text),
        draft=s.Draft(body=view.body, state=view.state, unavailable=view.unavailable),
        facts=[s.Fact(label=f.label, value=f.value, source=f.source) for f in view.facts],
        documents=_documents(stored.documents),
        checks=[
            s.GuardrailCheck(gate=str(c["gate"]), name=str(c["name"]), passed=bool(c["passed"]))
            for c in view.checks
        ],
    )
