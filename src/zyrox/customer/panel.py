"""The customer panel of one message in the Inbox (ADR-0023, Developer Guide 9.8).

The link row holds ids and a method only. The name and the refund are fetched live from the
client's system, read-only, and kept in memory for 5 minutes at most: never stored, never logged,
never put in an audit row. A match that is not verified (order id or phone) shows no fields and the
client's system is not even asked. If the system cannot be reached the panel says so; it never falls
back to old data.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from zyrox.customer.cache import TtlCache
from zyrox.customer.connector import CustomerConnector, RefundRecord, SourceConfig

UNAVAILABLE = "Customer system unavailable"
UNVERIFIED = "Possible match, not verified"
NO_MATCH = "No match"
CENTS = Decimal("0.01")

log = logging.getLogger("zyrox.customer")
Opener = Callable[[SourceConfig], CustomerConnector]


class RefundView(BaseModel):
    refund_id: str
    amount: Decimal
    currency: str
    status: str
    expected_by: datetime | None


class Panel(BaseModel):
    id: str | None
    display: str
    match_method: str
    summary: str
    owner_verified: bool
    refund: RefundView | None


@dataclass(frozen=True)
class LinkInfo:
    source_id: UUID
    ref: str | None
    method: str
    verified: bool
    config: SourceConfig


class _Fetched(BaseModel):
    name: str
    refund: RefundView | None


def link_info(session: Session, message_id: UUID) -> LinkInfo | None:
    """The message's link and its source's connection settings, or None if it has no link."""
    row = session.execute(
        text(
            "select l.customer_source_id, l.customer_ref, l.match_method, l.owner_verified,"
            " s.type, s.secret_ref, s.mapping"
            " from customer_links l join customer_sources s"
            " on s.tenant_id = l.tenant_id and s.id = l.customer_source_id"
            " where l.message_id = :m"
        ),
        {"m": message_id},
    ).one_or_none()
    if row is None:
        return None
    config = SourceConfig(type=row.type, secret_ref=row.secret_ref, mapping=row.mapping)
    return LinkInfo(
        row.customer_source_id, row.customer_ref, row.match_method, row.owner_verified, config
    )


def _latest_refund(connector: CustomerConnector, ref: str) -> RefundView | None:
    found: list[RefundRecord] = []
    for order in connector.orders_for(ref):
        found += connector.refunds_for_order(order.order_id)
    if not found:
        return None
    latest = max(found, key=lambda r: r.requested_at)
    return RefundView(
        refund_id=latest.refund_id,
        amount=latest.amount,
        currency=latest.currency,
        status=latest.status,
        expected_by=latest.expected_by,
    )


def _fetch(opener: Opener, config: SourceConfig, ref: str, sender_email: str) -> _Fetched:
    connector = opener(config)
    try:
        record = next((c for c in connector.find_by_email(sender_email) if c.ref == ref), None)
        if record is None:
            raise LookupError("the linked record was not found")
        return _Fetched(name=record.name, refund=_latest_refund(connector, ref))
    finally:
        connector.close()


def _summary(refund: RefundView | None) -> str:
    if refund is None:
        return "No refund on record."
    amount = refund.amount.quantize(CENTS)
    return f"Refund {refund.refund_id} is {refund.status}: {refund.currency} {amount}"


def build(
    tenant_id: UUID,
    message_id: UUID,
    link: LinkInfo,
    sender_email: str,
    opener: Opener,
    cache: TtlCache,
) -> Panel:
    if link.method == "none" or link.ref is None:
        return Panel(
            id=None,
            display=NO_MATCH,
            match_method="none",
            summary="",
            owner_verified=False,
            refund=None,
        )
    if not link.verified:
        return Panel(
            id=None,
            display=UNVERIFIED,
            match_method=link.method,
            summary="",
            owner_verified=False,
            refund=None,
        )
    ref = link.ref
    try:
        fetched: _Fetched = cache.get_or_load(
            tenant_id,
            link.source_id,
            "panel",
            ref,
            lambda: _fetch(opener, link.config, ref, sender_email),
        )
    except Exception as error:
        # Never log the error text: it may carry a connection detail. The type is enough.
        log.warning("customer_panel_unavailable id=%s error=%s", message_id, type(error).__name__)
        return Panel(
            id=None,
            display=UNAVAILABLE,
            match_method=link.method,
            summary="",
            owner_verified=False,
            refund=None,
        )
    return Panel(
        id=ref,
        display=fetched.name,
        match_method=link.method,
        summary=_summary(fetched.refund),
        owner_verified=True,
        refund=fetched.refund,
    )
