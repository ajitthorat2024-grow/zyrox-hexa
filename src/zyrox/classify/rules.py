"""Tier 1: phrase rules that are certain enough to skip the model (Developer Guide 9.7).

A rule fires only for a topic the tenant has. If phrases from two different topics appear, the
message is not certain and goes to the next tier.
"""

import re
from dataclasses import dataclass

I = re.IGNORECASE  # noqa: E741


@dataclass(frozen=True)
class Hit:
    topic: str
    intent: str
    action_level: str


# Every phrase rule asks the team to do or tell something, so each one needs action.
RULE_ACTION_LEVEL: dict[str, str] = {
    "REFUND_STATUS": "action_needed",
    "REFUND_REQUEST": "action_needed",
    "CANCEL_ORDER": "action_needed",
    "ADDRESS_CHANGE": "action_needed",
    "ORDER_STATUS": "action_needed",
    "INVOICE_REQUEST": "action_needed",
    "SALES_ENQUIRY": "action_needed",
}


def action_level_for(intent: str) -> str | None:
    return RULE_ACTION_LEVEL.get(intent)


RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "Refunds",
        "REFUND_STATUS",
        re.compile(
            r"where.{0,20}refund|refund status|status of (my|the) refund|"
            r"refund.{0,30}(not (yet )?(received|credited)|still)",
            I,
        ),
    ),
    (
        "Refunds",
        "REFUND_REQUEST",
        re.compile(
            r"(want|need|request|please).{0,25}refund|refund (my|the|this) (order|payment)", I
        ),
    ),
    ("Orders", "CANCEL_ORDER", re.compile(r"cancel (my |the |this )?order", I)),
    (
        "Orders",
        "ADDRESS_CHANGE",
        re.compile(r"(change|update|correct).{0,20}(delivery |shipping )?address", I),
    ),
    (
        "Orders",
        "ORDER_STATUS",
        re.compile(r"(where is|track|status of) (my|the) (order|package|parcel)|order status", I),
    ),
    ("Billing", "INVOICE_REQUEST", re.compile(r"\binvoice\b|\bgst bill\b|tax invoice", I)),
    (
        "Sales",
        "SALES_ENQUIRY",
        re.compile(r"(bulk|wholesale) (order|price|pricing|discount)|price list|quotation", I),
    ),
)


def match(text: str, topics: list[str]) -> Hit | None:
    fired = [(t, i) for t, i, pattern in RULES if t in topics and pattern.search(text)]
    if not fired or len({topic for topic, _ in fired}) != 1:
        return None
    topic, intent = fired[0]
    return Hit(topic, intent, RULE_ACTION_LEVEL[intent])
