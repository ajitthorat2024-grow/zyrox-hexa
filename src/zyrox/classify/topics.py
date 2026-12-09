"""A tenant's topics (the allowed categories, G4) and the fixed list of intents."""

from sqlalchemy import text
from sqlalchemy.orm import Session

OTHER = "Other"
DEFAULT_TOPICS: tuple[tuple[str, str], ...] = (
    ("Refunds", "Refund requests and refund status"),
    ("Orders", "Order status, cancellations and address changes"),
    ("Delivery", "Late, lost or damaged deliveries"),
    ("Billing", "Invoices, payments and charges"),
    ("Complaints", "Unhappy customers and service problems"),
    ("Sales", "Questions before buying, bulk and price enquiries"),
    (OTHER, "Anything else"),
)
INTENTS: tuple[str, ...] = (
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


def ensure_topics(session: Session) -> list[str]:
    """The tenant's active topic names. A tenant with none yet gets the defaults."""
    names = _active(session)
    if names:
        return names
    for name, description in DEFAULT_TOPICS:
        session.execute(
            text(
                "insert into topics (tenant_id, name, description)"
                " values (nullif(current_setting('app.tenant_id', true), '')::uuid, :n, :d)"
                " on conflict (tenant_id, name) do nothing"
            ),
            {"n": name, "d": description},
        )
    return _active(session)


def _active(session: Session) -> list[str]:
    return list(
        session.execute(
            text("select name from topics where active order by created_at, name")
        ).scalars()
    )
