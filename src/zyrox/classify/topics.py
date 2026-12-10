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
# A dev-only set that fits a personal inbox. Select it with `scripts/use_topic_set.py`.
DEMO_TOPICS: tuple[tuple[str, str], ...] = (
    ("Job alert", "Job listings, recruiter messages and application updates"),
    ("Bank/transaction", "Bank, card and payment messages: debits, credits, statements, bills"),
    ("Order/delivery", "Orders placed, shipped or delivered, and invoices for purchases"),
    (
        "Newsletter/promo",
        "Newsletters, offers, marketing and news digests nobody asked a question in",
    ),
    ("Account/security", "Sign-in codes, password and security alerts, account notices"),
    ("Personal/needs reply", "A real person writing to the owner and expecting an answer"),
    (OTHER, "Anything else"),
)
TOPIC_SETS: dict[str, tuple[tuple[str, str], ...]] = {
    "support": DEFAULT_TOPICS,
    "demo": DEMO_TOPICS,
}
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


def descriptions(session: Session) -> dict[str, str]:
    """Active topic name -> what it means, shown in the prompt so topics can be told apart."""
    rows = session.execute(text("select name, description from topics where active")).all()
    return {str(r.name): str(r.description) for r in rows}


def apply_topic_set(session: Session, set_name: str) -> list[str]:
    """Make the tenant's active topics exactly the named set (a dev tool, never run by the app).

    Topics outside the set are switched off, not deleted, so old classifications keep their label.
    """
    wanted = TOPIC_SETS[set_name]
    for name, description in wanted:
        session.execute(
            text(
                "insert into topics (tenant_id, name, description)"
                " values (nullif(current_setting('app.tenant_id', true), '')::uuid, :n, :d)"
                " on conflict (tenant_id, name) do update"
                " set description = excluded.description, active = true"
            ),
            {"n": name, "d": description},
        )
    session.execute(
        text("update topics set active = false where not (name = any(:names))"),
        {"names": [name for name, _ in wanted]},
    )
    return _active(session)
