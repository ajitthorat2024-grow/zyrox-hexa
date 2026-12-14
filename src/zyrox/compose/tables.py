"""Decision tables: answer from the record, or send to a person (ADR-0026, ADR-0025).

Pure functions, no input or output. A `Plan` holds template ids, reason codes and field references
only; the one customer value it may carry is the chosen order id, which the grounding check needs.
"""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from zyrox.customer.context import CustomerContext, OrderView

REFUND_SLOTS = {
    "customer_name": "customers.name",
    "refund_id": "refunds.refund_id",
    "refund_amount": "refunds.amount",
}


class Action(StrEnum):
    ANSWER = "answer"
    ESCALATE = "escalate"


class Plan(BaseModel):
    model_config = ConfigDict(frozen=True)

    action: Action
    template: str | None
    reason_code: str | None
    slots: dict[str, str]
    order_id: str | None = None


def _escalate(code: str) -> Plan:
    return Plan(action=Action.ESCALATE, template=None, reason_code=code, slots={})


def _answer(template: str, slots: dict[str, str], order_id: str | None = None) -> Plan:
    return Plan(
        action=Action.ANSWER, template=template, reason_code=None, slots=slots, order_id=order_id
    )


def _utc(moment: datetime) -> datetime:
    """A time without a zone is read as UTC."""
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment


def plan_refund_status(ctx: CustomerContext, now: datetime) -> Plan:
    refund = ctx.refund
    if refund is None:
        return _escalate("no_refund_found")
    status = refund.status.strip().lower()
    if status == "approved":
        if refund.expected_by is not None and _utc(refund.expected_by) > _utc(now):
            return _answer("refund_approved", dict(REFUND_SLOTS))
        return _escalate("refund_overdue")
    if status == "processing":
        return _answer("refund_processing", dict(REFUND_SLOTS))
    if status == "rejected":
        return _escalate("refund_rejected")
    return _escalate("unknown_status")


def _choose_order(ctx: CustomerContext, order_id: str | None) -> OrderView | str:
    """The customer's order, or the reason code when it cannot be chosen."""
    if order_id is not None:
        wanted = order_id.strip().lower()
        match = next((o for o in ctx.orders if o.order_id.lower() == wanted), None)
        return match if match is not None else "order_ambiguous"
    if not ctx.orders:
        return "no_order_found"
    return ctx.orders[0] if len(ctx.orders) == 1 else "order_ambiguous"


def plan_delivery_status(
    ctx: CustomerContext, order_id: str | None, status_words: dict[str, str]
) -> Plan:
    chosen = _choose_order(ctx, order_id)
    if isinstance(chosen, str):
        return _escalate(chosen)
    word = status_words.get(chosen.status.strip().lower())
    if word is None:
        return _escalate("unknown_status")
    slots = {
        "customer_name": "customers.name",
        "order_id": "orders.order_id",
        "order_status": word,
    }
    return _answer("delivery_status", slots, chosen.order_id)


def plan_for_intent(
    intent: str,
    ctx: CustomerContext,
    *,
    now: datetime,
    order_id: str | None,
    status_words: dict[str, str],
) -> Plan | None:
    if intent == "REFUND_STATUS":
        return plan_refund_status(ctx, now)
    if intent == "ORDER_STATUS":
        return plan_delivery_status(ctx, order_id, status_words)
    if intent == "DELIVERY_ISSUE":
        return _escalate("delivery_issue")
    return None
