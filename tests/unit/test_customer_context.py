"""M5.2b-2: `fetch_context` reads the customer record live, read-only, and keeps nothing."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from tests.fakes.customer import FakeCustomerSystem, person
from zyrox.customer.connector import (
    CustomerConnector,
    OrderRecord,
    RefundRecord,
    SourceConfig,
)
from zyrox.customer.context import CustomerContext, OrderView, fetch_context
from zyrox.customer.panel import RefundView

CONFIG = SourceConfig(type="postgres", secret_ref="file:invented", mapping={})  # noqa: S106
EMAIL = "asha.rao@mail-1.example"
REF = "C90001"
READ_ONLY_CALLS = {"email", "orders_for", "refunds"}


def order(order_id: str, status: str = "shipped", total: str = "2450.00") -> OrderRecord:
    return OrderRecord(order_id=order_id, status=status, total=Decimal(total), currency="INR")


def refund(
    refund_id: str, order_id: str, requested: datetime, status: str = "approved"
) -> RefundRecord:
    return RefundRecord(
        refund_id=refund_id,
        order_id=order_id,
        amount=Decimal("1234.50"),
        currency="INR",
        status=status,
        requested_at=requested,
        expected_by=datetime(2026, 12, 20, tzinfo=UTC),
    )


def system() -> FakeCustomerSystem:
    return FakeCustomerSystem(
        [person(REF, EMAIL, "+91 98765 40001", "Asha Rao")],
        orders={
            "ZR-2026-001005": (REF, order("ZR-2026-001005")),
            "ZR-2026-001006": (REF, order("ZR-2026-001006", "placed", "99.00")),
        },
        refunds=[
            refund("RF-000100", "ZR-2026-001005", datetime(2026, 12, 1, tzinfo=UTC), "paid"),
            refund("RF-000123", "ZR-2026-001006", datetime(2026, 12, 9, tzinfo=UTC)),
        ],
    )


def opener_for(fake: FakeCustomerSystem):  # type: ignore[no-untyped-def]  # test helper
    def opener(config: SourceConfig) -> CustomerConnector:
        assert config is CONFIG
        return fake

    return opener


def test_it_returns_the_name_the_latest_refund_and_every_order() -> None:
    ctx = fetch_context(opener_for(system()), CONFIG, REF, EMAIL)
    assert ctx.name == "Asha Rao"
    assert ctx.refund is not None and ctx.refund.refund_id == "RF-000123"
    assert sorted(o.order_id for o in ctx.orders) == ["ZR-2026-001005", "ZR-2026-001006"]


def test_the_refund_is_the_panels_view_with_decimal_money_and_currency() -> None:
    ctx = fetch_context(opener_for(system()), CONFIG, REF, EMAIL)
    assert isinstance(ctx.refund, RefundView)
    assert ctx.refund.amount == Decimal("1234.50")
    assert isinstance(ctx.refund.amount, Decimal)
    assert ctx.refund.currency == "INR"
    assert ctx.refund.status == "approved"
    assert ctx.refund.expected_by == datetime(2026, 12, 20, tzinfo=UTC)


def test_orders_carry_decimal_totals_with_currency() -> None:
    ctx = fetch_context(opener_for(system()), CONFIG, REF, EMAIL)
    placed = next(o for o in ctx.orders if o.order_id == "ZR-2026-001006")
    assert isinstance(placed, OrderView)
    assert (placed.status, placed.total, placed.currency) == ("placed", Decimal("99.00"), "INR")
    assert isinstance(placed.total, Decimal)


def test_a_customer_with_no_refund_has_none() -> None:
    fake = system()
    fake.refunds = []
    assert fetch_context(opener_for(fake), CONFIG, REF, EMAIL).refund is None


def test_a_customer_with_no_orders_has_an_empty_list() -> None:
    fake = system()
    fake.orders = {}
    ctx = fetch_context(opener_for(fake), CONFIG, REF, EMAIL)
    assert ctx.orders == [] and ctx.refund is None


def test_it_only_reads() -> None:
    fake = system()
    fetch_context(opener_for(fake), CONFIG, REF, EMAIL)
    assert {kind for kind, _ in fake.calls} <= READ_ONLY_CALLS
    assert fake.lookups("email") == 1


def test_the_connector_is_closed_after_a_good_read() -> None:
    fake = system()
    fetch_context(opener_for(fake), CONFIG, REF, EMAIL)
    assert fake.closed


def test_the_connector_is_closed_even_when_it_fails() -> None:
    fake = system()
    fake.error = ConnectionError("the customer system is down")
    with pytest.raises(ConnectionError):
        fetch_context(opener_for(fake), CONFIG, REF, EMAIL)
    assert fake.closed


def test_a_down_customer_system_raises_and_returns_nothing() -> None:
    fake = system()
    fake.error = TimeoutError("slow")
    with pytest.raises(TimeoutError):
        fetch_context(opener_for(fake), CONFIG, REF, EMAIL)


def test_a_missing_record_raises_lookup_error_and_still_closes() -> None:
    fake = system()
    with pytest.raises(LookupError):
        fetch_context(opener_for(fake), CONFIG, "C-NOT-THERE", EMAIL)
    assert fake.closed


def test_a_record_with_another_email_is_not_found() -> None:
    fake = system()
    with pytest.raises(LookupError):
        fetch_context(opener_for(fake), CONFIG, REF, "someone.else@mail-9.example")


def test_the_context_is_frozen_and_is_a_plain_in_memory_value() -> None:
    ctx = fetch_context(opener_for(system()), CONFIG, REF, EMAIL)
    assert isinstance(ctx, CustomerContext)
    with pytest.raises(ValueError, match=r"(?s).+"):
        ctx.name = "Someone Else"  # type: ignore[misc]
