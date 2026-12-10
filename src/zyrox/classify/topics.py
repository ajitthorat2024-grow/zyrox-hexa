"""A mailbox type's topics (the allowed categories, G4) and fixed intents (ADR-0013, ADR-0016).

The mailbox type, set by a person, picks both lists: a `company` mailbox uses the tenant's support
topics and support intents; a `personal` mailbox uses the personal topics and personal intents.
The model never guesses which kind of inbox it is looking at.
"""

from typing import Literal, get_args

from sqlalchemy import text
from sqlalchemy.orm import Session

MailboxType = Literal["company", "personal"]
MAILBOX_TYPES: tuple[str, ...] = get_args(MailboxType)

OTHER = "Other"
COMPANY_TOPICS: tuple[tuple[str, str], ...] = (
    ("Refunds", "Refund requests and refund status"),
    ("Orders", "Order status, cancellations and address changes"),
    ("Delivery", "Late, lost or damaged deliveries"),
    ("Billing", "Invoices, payments and charges"),
    ("Complaints", "Unhappy customers and service problems"),
    ("Sales", "Questions before buying, bulk and price enquiries"),
    (OTHER, "Anything else"),
)
PERSONAL_TOPICS: tuple[tuple[str, str], ...] = (
    ("Job alert", "Job listings, recruiter messages and application updates"),
    ("Bank/transaction", "Bank, card and payment messages: debits, credits, statements, bills"),
    ("Order/delivery", "Orders placed, shipped or delivered, and invoices for purchases"),
    ("Newsletter/promo", "Newsletters, offers, marketing and news digests"),
    ("Account/security", "Sign-in codes, password and security alerts, account notices"),
    ("Personal/needs reply", "A real person writing to the owner and expecting an answer"),
    (OTHER, "Anything else"),
)
TOPIC_SETS: dict[str, tuple[tuple[str, str], ...]] = {
    "company": COMPANY_TOPICS,
    "personal": PERSONAL_TOPICS,
}
DEFAULT_TOPICS = COMPANY_TOPICS  # the product default

COMPANY_INTENTS: tuple[str, ...] = (
    "REFUND_STATUS",
    "REFUND_REQUEST",
    "ORDER_STATUS",
    "CANCEL_ORDER",
    "ADDRESS_CHANGE",
    "DELIVERY_ISSUE",
    "INVOICE_REQUEST",
    "PAYMENT_ISSUE",
    "COMPLAINT",
    "SALES_ENQUIRY",
    "GENERAL_QUESTION",
    "OTHER",
)
PERSONAL_INTENTS: tuple[tuple[str, str], ...] = (
    ("NEEDS_REPLY", "a person is waiting for the owner's answer"),
    ("VERIFY_ACCOUNT", "asks the owner to confirm, verify or sign in to something"),
    ("PAYMENT_DUE", "a bill, fee or payment must be paid by a date"),
    ("NO_ACTION", "nothing for the owner to do"),
    ("OTHER", "none of the above"),
)
INTENTS = COMPANY_INTENTS  # the product default
INTENT_SETS: dict[str, tuple[str, ...]] = {
    "company": COMPANY_INTENTS,
    "personal": tuple(name for name, _ in PERSONAL_INTENTS),
}
ACTION_LEVELS: tuple[str, ...] = ("action_needed", "info_only", "promotional")


def intents_for(mailbox_type: str) -> tuple[str, ...]:
    return INTENT_SETS[mailbox_type]


def ensure_topics(session: Session, mailbox_type: str = "company") -> list[str]:
    """The tenant's active topic names for this mailbox type, created on first use."""
    names = _active(session, mailbox_type)
    if names:
        return names
    for name, description in TOPIC_SETS[mailbox_type]:
        session.execute(
            text(
                "insert into topics (tenant_id, mailbox_type, name, description)"
                " values (nullif(current_setting('app.tenant_id', true), '')::uuid, :m, :n, :d)"
                " on conflict (tenant_id, mailbox_type, name) do nothing"
            ),
            {"m": mailbox_type, "n": name, "d": description},
        )
    return _active(session, mailbox_type)


def descriptions(session: Session, mailbox_type: str = "company") -> dict[str, str]:
    """Active topic name -> what it means, shown in the prompt so topics can be told apart."""
    rows = session.execute(
        text("select name, description from topics where active and mailbox_type = :m"),
        {"m": mailbox_type},
    ).all()
    return {str(r.name): str(r.description) for r in rows}


def _active(session: Session, mailbox_type: str) -> list[str]:
    return list(
        session.execute(
            text(
                "select name from topics where active and mailbox_type = :m"
                " order by created_at, name"
            ),
            {"m": mailbox_type},
        ).scalars()
    )
