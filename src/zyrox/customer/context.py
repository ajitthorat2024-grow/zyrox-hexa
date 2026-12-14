"""The customer record a reply is built from (ADR-0026): read live, read-only, kept in memory.

Nothing here is stored or logged. Errors propagate; the caller decides what to do with them.
"""

from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from zyrox.customer.connector import SourceConfig
from zyrox.customer.panel import Opener, RefundView, _latest_refund


class OrderView(BaseModel):
    order_id: str
    status: str
    total: Decimal
    currency: str


class CustomerContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    refund: RefundView | None
    orders: list[OrderView]


def fetch_context(
    opener: Opener, config: SourceConfig, ref: str, sender_email: str
) -> CustomerContext:
    connector = opener(config)
    try:
        record = next((c for c in connector.find_by_email(sender_email) if c.ref == ref), None)
        if record is None:
            raise LookupError("the linked record was not found")
        orders = [
            OrderView(order_id=o.order_id, status=o.status, total=o.total, currency=o.currency)
            for o in connector.orders_for(ref)
        ]
        return CustomerContext(
            name=record.name, refund=_latest_refund(connector, ref), orders=orders
        )
    finally:
        connector.close()
