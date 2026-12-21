"""The draft of one message, filled live for the Inbox (ADR-0026 decisions 2, 5 and 7).

Read-only. The stored draft holds the approved wording with `{{slot}}` tokens and references to
record fields. Here each slot is filled from the customer's record, read now through the 5-minute
cache, and the grounding check (G6b) runs again on the filled text. If the customer system cannot be
reached, a reference is gone, the wording is no longer approved or the check fails, the draft is
"unavailable": no body and no values. Nothing is written, sent or logged except ids and error types.
"""

import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from zyrox.compose.service import money
from zyrox.compose.templates import REPLIES_DIR, Template, load_template, render
from zyrox.customer.cache import TtlCache
from zyrox.customer.context import CustomerContext, fetch_context
from zyrox.customer.panel import LinkInfo, Opener, link_info
from zyrox.guardrails.grounding import Allowed, grounding_check

log = logging.getLogger("zyrox.compose")
NONE_TEXT = "No draft was written for this message."
CHECKED_NOW = "grounding (checked again now)"
TEMPLATE_ID = re.compile(r"[a-z_]+")


class FactOut(BaseModel):
    label: str
    value: str | None
    source: str


class DraftView(BaseModel):
    state: Literal["draft", "person", "none"]
    draft_only: bool = True
    review_status: str | None = None
    mode: Literal["draft", "person"] | None = None
    reason_code: str | None = None
    reason_text: str
    confidence: float | None = None
    intent: str | None = None
    topic: str | None = None
    policy_version: int | None = None
    template_id: str | None = None
    template_version: int | None = None
    unavailable: bool = False
    body: str | None = None
    facts: list[FactOut] = []
    checks: list[dict[str, Any]] = []
    trace_id: str | None = None


@dataclass(frozen=True)
class Stored:
    """Everything read from our own tables: ids, codes and the wording with tokens."""

    view: DraftView  # state none or person, or the draft with no body yet
    from_addr: str
    facts: list[dict[str, Any]]
    checks: list[dict[str, Any]]
    body_template: str
    link: LinkInfo | None
    documents: list[dict[str, Any]] = field(default_factory=list)


def _value(ctx: CustomerContext, template: Template, fact: dict[str, Any]) -> str | None:
    table, field, ref = fact.get("source_table"), fact.get("field"), fact.get("source_ref")
    refund = ctx.refund
    order = next((o for o in ctx.orders if o.order_id == ref), None)
    if (table, field) == ("customers", "name"):
        return ctx.name
    if table == "refunds" and refund is not None and refund.refund_id == ref:
        if field == "refund_id":
            return refund.refund_id
        if field == "amount":
            return money(refund.amount, refund.currency)
    if table == "orders" and order is not None:
        if field == "order_id":
            return order.order_id
        if field == "status":
            return template.status_words.get(order.status)
    return None


def fill_draft(
    body_template: str, facts: list[dict[str, Any]], ctx: CustomerContext, template: Template
) -> tuple[str, list[FactOut]] | None:
    """The wording with each slot filled from the record, and the facts with their live values.

    None if any stored reference cannot be filled now (the record changed): shown as unavailable.
    """
    shown: list[FactOut] = []
    values: dict[str, str] = {}
    for fact in facts:
        value = _value(ctx, template, fact)
        if value is None:
            return None
        values[str(fact.get("slot"))] = value
        source = f"{fact['source_table']} {fact['source_ref']} · {fact['field']}"
        shown.append(FactOut(label=str(fact["label"]), value=value, source=source))
    try:
        return render(template.model_copy(update={"body": body_template}), values), shown
    except ValueError:
        return None  # a slot has no stored fact, or the status word is not approved


def _allowed_now(ctx: CustomerContext) -> Allowed:
    ids = {o.order_id for o in ctx.orders}
    amounts: set[Decimal] = set()
    currency = "INR"
    if ctx.refund is not None:
        ids.add(ctx.refund.refund_id)
        amounts.add(ctx.refund.amount)
        currency = ctx.refund.currency
    return Allowed(amounts=amounts, ids=ids, names={ctx.name}, currency=currency)


def _checks_now(stored: list[dict[str, Any]], passed: bool) -> list[dict[str, Any]]:
    now = {"gate": "G6b", "name": CHECKED_NOW, "passed": passed}
    kept = [c for c in stored if c.get("gate") != "G6b"]
    return [*kept, now]


def _hidden(stored: Stored) -> DraftView:
    """The draft with no body and no values (customer system down, record or wording changed)."""
    facts = [
        FactOut(
            label=str(f["label"]),
            value=None,
            source=f"{f['source_table']} {f['source_ref']} · {f['field']}",
        )
        for f in stored.facts
    ]
    return stored.view.model_copy(update={"unavailable": True, "facts": facts, "checks": []})


def read_stored(session: Session, message_id: UUID) -> Stored | None:
    """Our own tables only. None if the message is not ready or not this tenant's."""
    mail = session.execute(
        text(
            "select m.from_addr, c.topic, c.intent, c.confidence from inbound_messages m"
            " left join classifications c on c.inbound_message_id = m.id"
            " where m.id = :i and m.state = 'ready'"
        ),
        {"i": message_id},
    ).one_or_none()
    if mail is None:
        return None
    item = session.execute(
        text(
            "select r.status, r.reason_code, r.reason_text, r.trace_id, d.template_id,"
            " d.template_version, d.body_template, d.facts, d.checks, d.policy_version,"
            " d.documents"
            " from review_items r left join draft_replies d"
            " on d.tenant_id = r.tenant_id and d.review_item_id = r.id"
            " where r.inbound_message_id = :i"
        ),
        {"i": message_id},
    ).one_or_none()
    if item is None:
        view = DraftView(state="none", reason_text=NONE_TEXT)
        return Stored(view, str(mail.from_addr), [], [], "", None)
    is_draft = item.body_template is not None
    view = DraftView(
        state="draft" if is_draft else "person",
        review_status=item.status,
        mode="draft" if is_draft else "person",
        reason_code=item.reason_code,
        reason_text=item.reason_text,
        confidence=float(mail.confidence) if mail.confidence is not None else None,
        intent=mail.intent,
        topic=mail.topic,
        policy_version=item.policy_version,
        template_id=item.template_id,
        template_version=item.template_version,
        trace_id=item.trace_id,
    )
    if not is_draft:
        return Stored(view, str(mail.from_addr), [], [], "", None)
    return Stored(
        view,
        str(mail.from_addr),
        list(item.facts),
        list(item.checks),
        str(item.body_template),
        link_info(session, message_id),
        list(item.documents or []),
    )


def build_view(
    stored: Stored,
    message_id: UUID,
    *,
    opener: Opener,
    cache: TtlCache,
    tenant_id: UUID,
    templates_dir: Path = REPLIES_DIR,
) -> DraftView:
    """Fill the stored draft from the live record. Call it with no database session held."""
    if stored.view.state != "draft":
        return stored.view
    link = stored.link
    template_id = stored.view.template_id or ""
    try:
        if not TEMPLATE_ID.fullmatch(template_id):
            raise ValueError("bad template id")
        template = load_template(template_id, templates_dir)
        if link is None or link.ref is None or not link.verified:
            raise LookupError("no verified link")
        ref = link.ref
        ctx: CustomerContext = cache.get_or_load(
            tenant_id,
            link.source_id,
            "compose_ctx",
            ref,
            lambda: fetch_context(opener, link.config, ref, stored.from_addr),
        )
    except Exception as error:  # never log the error text: it may carry a connection detail
        log.warning("draft_view_unavailable id=%s error=%s", message_id, type(error).__name__)
        return _hidden(stored)
    filled = fill_draft(stored.body_template, stored.facts, ctx, template)
    if filled is None:
        log.warning("draft_view_unavailable id=%s error=record_changed", message_id)
        return _hidden(stored)
    body, facts = filled
    if not grounding_check(body, _allowed_now(ctx)).passed:
        log.warning("draft_view_unavailable id=%s error=grounding_failed", message_id)
        hidden = _hidden(stored)
        return hidden.model_copy(update={"checks": _checks_now(stored.checks, False)})
    return stored.view.model_copy(
        update={"body": body, "facts": facts, "checks": _checks_now(stored.checks, True)}
    )


def load_draft_view(
    session: Session,
    message_id: UUID,
    *,
    opener: Opener,
    cache: TtlCache,
    tenant_id: UUID,
    templates_dir: Path = REPLIES_DIR,
) -> DraftView | None:
    """Both steps in one call. None if there is no such ready message for this tenant."""
    stored = read_stored(session, message_id)
    if stored is None:
        return None
    return build_view(
        stored,
        message_id,
        opener=opener,
        cache=cache,
        tenant_id=tenant_id,
        templates_dir=templates_dir,
    )
