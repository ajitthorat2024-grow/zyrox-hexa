"""An in-memory customer system for the resolver and job tests (M4.5b). Invented data only."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from zyrox.customer.connector import CustomerRecord, OrderRecord, RefundRecord

MAX_ROWS = 5


def digits(value: str) -> str:
    return "".join(ch for ch in value if ch.isdigit())


def person(
    ref: str, email: str, phone: str | None = None, name: str = "Invented Person"
) -> CustomerRecord:
    return CustomerRecord(ref=ref, name=name, email=email, phone=phone)


class FakeCustomerSystem:
    """Same methods as `CustomerConnector`; counts calls and can be made to fail."""

    def __init__(
        self,
        customers: list[CustomerRecord] | None = None,
        orders: dict[str, tuple[str, OrderRecord]] | None = None,
        refunds: list[RefundRecord] | None = None,
    ) -> None:
        self.customers = customers or []
        self.orders = orders or {}  # order id -> (customer ref, order)
        self.refunds = refunds or []
        self.calls: list[tuple[str, str]] = []
        self.error: Exception | None = None
        self.closed = False

    def _hit(self, kind: str, value: str) -> None:
        self.calls.append((kind, value))
        if self.error is not None:
            raise self.error

    def find_by_email(self, email: str) -> list[CustomerRecord]:
        self._hit("email", email)
        return [c for c in self.customers if c.email.lower() == email.lower()][:MAX_ROWS]

    def find_by_phone(self, phone: str) -> list[CustomerRecord]:
        self._hit("phone", phone)
        want = digits(phone)[-10:]
        return [c for c in self.customers if c.phone and digits(c.phone)[-10:] == want][:MAX_ROWS]

    def find_by_order(self, order_id: str) -> tuple[CustomerRecord, OrderRecord] | None:
        self._hit("order", order_id)
        found = self.orders.get(order_id)
        if found is None:
            return None
        ref, order = found
        owner = next(c for c in self.customers if c.ref == ref)
        return owner, order

    def orders_for(self, ref: str) -> list[OrderRecord]:
        self._hit("orders_for", ref)
        return [o for r, o in self.orders.values() if r == ref][:MAX_ROWS]

    def refunds_for_order(self, order_id: str) -> list[RefundRecord]:
        self._hit("refunds", order_id)
        return [r for r in self.refunds if r.order_id == order_id][:MAX_ROWS]

    def customer_count(self) -> int:
        self._hit("count", "")
        return len(self.customers)

    def prove_read_only(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    def lookups(self, kind: str) -> int:
        return sum(1 for k, _ in self.calls if k == kind)


def an_order(order_id: str = "ZR-2026-009001", total: str = "2450.00") -> OrderRecord:
    return OrderRecord(order_id=order_id, status="delivered", total=Decimal(total), currency="INR")


def a_refund(order_id: str = "ZR-2026-009001") -> RefundRecord:
    return RefundRecord(
        refund_id="RF-009001",
        order_id=order_id,
        amount=Decimal("1234.50"),
        currency="INR",
        status="pending",
        requested_at=datetime(2026, 12, 1, tzinfo=UTC),
        expected_by=datetime(2026, 12, 9, tzinfo=UTC),
    )


def a_small_world() -> FakeCustomerSystem:
    """Asha (unique email, one order with a refund), two people sharing one email, and a phone."""
    asha = person("C90001", "asha.rao@mail-1.example", "+91 98765 40001", "Asha Rao")
    bina = person("C90002", "bina.das@mail-2.example", "+91 98765 40002", "Bina Das")
    twin_a = person("C90003", "shared@mail-3.example", "+91 98765 40003", "Twin One")
    twin_b = person("C90004", "shared@mail-3.example", "+91 98765 40004", "Twin Two")
    same_phone_a = person("C90005", "p1@mail-4.example", "+91 98765 40009", "Phone One")
    same_phone_b = person("C90006", "p2@mail-4.example", "98765 40009", "Phone Two")
    return FakeCustomerSystem(
        [asha, bina, twin_a, twin_b, same_phone_a, same_phone_b],
        orders={
            "ZR-2026-009001": ("C90001", an_order("ZR-2026-009001")),
            "ZR-2026-009002": ("C90002", an_order("ZR-2026-009002", "999.00")),
            "ZR-2026-009003": ("C90003", an_order("ZR-2026-009003", "100.00")),
        },
        refunds=[a_refund("ZR-2026-009001")],
    )


def private_values(system: FakeCustomerSystem) -> list[Any]:
    """Everything personal in the fake system, for 'never logged / never stored' assertions."""
    out: list[Any] = []
    for c in system.customers:
        out += [c.name, c.email]
        if c.phone:
            out += [c.phone, digits(c.phone)]
    out += ["1234.50", "2450.00"]
    return out
