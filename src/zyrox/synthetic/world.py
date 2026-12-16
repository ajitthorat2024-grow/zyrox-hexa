"""The invented company: customers, orders and refunds, the same for the same seed."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from zyrox.synthetic.rng import SEED, rng

ANCHOR = datetime(2026, 12, 1, tzinfo=UTC)
CENT = Decimal("0.01")

FIRST_NAMES = (
    "Aarav", "Vihaan", "Ishaan", "Kabir", "Rohan", "Arjun", "Karan", "Dev", "Neel", "Yash",
    "Ananya", "Diya", "Meera", "Riya", "Kavya", "Isha", "Pooja", "Sneha", "Tara", "Nisha",
)  # fmt: skip
LAST_NAMES = (
    "Sharma", "Iyer", "Nair", "Reddy", "Patel", "Mehta", "Gupta", "Joshi", "Kulkarni", "Menon",
    "Bose", "Das", "Rao", "Singh", "Verma", "Shetty", "Chopra", "Desai", "Pillai", "Banerjee",
)  # fmt: skip
CITIES = ("Mumbai", "Pune", "Bengaluru", "Chennai", "Hyderabad", "Kolkata", "Delhi", "Ahmedabad")
TIERS = ("standard", "silver", "gold")
ORDER_STATUSES = ("placed", "shipped", "delivered", "delivered", "delivered", "cancelled")
REFUND_STATUSES = ("requested", "approved", "paid", "paid", "rejected")
CATALOG = (
    ("Cotton kurta", Decimal("899.00")),
    ("Running shoes", Decimal("2499.00")),
    ("Steel water bottle", Decimal("449.00")),
    ("Wireless earbuds", Decimal("1799.00")),
    ("Backpack", Decimal("1299.00")),
    ("Desk lamp", Decimal("749.00")),
    ("Yoga mat", Decimal("599.00")),
    ("Silk saree", Decimal("4599.00")),
)


@dataclass(frozen=True)
class Customer:
    key: str
    name: str
    email: str
    phone: str
    city: str
    tier: str
    created_at: datetime


@dataclass(frozen=True)
class Order:
    order_id: str
    customer_key: str
    placed_at: datetime
    status: str
    total: Decimal
    items: tuple[tuple[str, int], ...]
    currency: str = "INR"


@dataclass(frozen=True)
class Refund:
    refund_id: str
    order_id: str
    amount: Decimal
    status: str
    requested_at: datetime
    expected_by: datetime
    currency: str = "INR"


@dataclass(frozen=True)
class World:
    customers: tuple[Customer, ...]
    orders: tuple[Order, ...]
    refunds: tuple[Refund, ...]


def _customers(seed: int, count: int) -> tuple[Customer, ...]:
    stream = rng(seed, "customers")
    phones = stream.sample(range(10_000), count)
    made: list[Customer] = []
    for i in range(count):
        first, last = stream.choice(FIRST_NAMES), stream.choice(LAST_NAMES)
        domain = f"mail-{stream.randint(1, 4)}.example"
        made.append(
            Customer(
                key=f"C{i + 1:05d}",
                name=f"{first} {last}",
                email=f"{first}.{last}.{i + 1:03d}@{domain}".lower(),
                phone=f"+91 98765 4{phones[i]:04d}",
                city=stream.choice(CITIES),
                tier=stream.choice(TIERS),
                created_at=ANCHOR - timedelta(days=stream.randint(300, 600)),
            )
        )
    return tuple(made)


def _orders(seed: int, customers: tuple[Customer, ...]) -> tuple[Order, ...]:
    stream = rng(seed, "orders")
    made: list[Order] = []
    for customer in customers:
        for _ in range(stream.choices((1, 2, 3, 4), weights=(2, 3, 3, 2))[0]):
            lines = tuple(
                (name, stream.randint(1, 2))
                for name, _price in stream.sample(CATALOG, stream.randint(1, 3))
            )
            prices = dict(CATALOG)
            total = sum((prices[n] * q for n, q in lines), Decimal(0)).quantize(CENT)
            made.append(
                Order(
                    order_id=f"ZR-2026-{len(made) + 1001:06d}",
                    customer_key=customer.key,
                    placed_at=ANCHOR - timedelta(minutes=stream.randint(0, 300 * 24 * 60)),
                    status=stream.choice(ORDER_STATUSES),
                    total=total,
                    items=lines,
                )
            )
    return tuple(made)


def _refunds(seed: int, orders: tuple[Order, ...]) -> tuple[Refund, ...]:
    stream = rng(seed, "refunds")
    made: list[Refund] = []
    for order in orders:
        if stream.random() >= 0.2:
            continue
        share = Decimal(stream.choice((25, 50, 75, 100))) / 100
        requested = order.placed_at + timedelta(days=stream.randint(1, 20))
        made.append(
            Refund(
                refund_id=f"RF-{len(made) + 1:06d}",
                order_id=order.order_id,
                amount=(order.total * share).quantize(CENT),
                status=stream.choice(REFUND_STATUSES),
                requested_at=requested,
                expected_by=requested + timedelta(days=stream.randint(5, 10)),
            )
        )
    return tuple(made)


RESERVED_SUFFIXES = (".example", ".test", ".invalid", ".localhost")  # RFC 2606
RESERVED_DOMAINS = ("example.com", "example.net", "example.org")


def is_reserved_address(address: str) -> bool:
    """True only for an address on a reserved (never real) domain: the privacy guard."""
    parts = address.split("@")
    if len(parts) != 2 or not parts[0]:
        return False
    domain = parts[1].lower()
    if domain in RESERVED_DOMAINS or domain.endswith(tuple(f".{d}" for d in RESERVED_DOMAINS)):
        return True
    return any(domain.endswith(s) and domain != s for s in RESERVED_SUFFIXES)


@dataclass(frozen=True)
class SenderOverlay:
    """Counts only; never an address."""

    customers: int
    orders_moved: int
    skipped_not_reserved: int
    skipped_already_customer: int


def with_senders(world: World, senders: Mapping[str, Sequence[str]]) -> tuple[World, SenderOverlay]:
    """Add one customer per reserved sender address and give each the existing orders it quotes.

    Deterministic: addresses are lower-cased and handled in sorted order; the first sender to
    quote an order id owns it. Addresses that are not reserved, or already a customer, are skipped.
    """
    merged: dict[str, list[str]] = {}
    for address, quoted in senders.items():
        merged.setdefault(address.strip().lower(), []).extend(quoted)
    known = {c.email.lower() for c in world.customers}
    owners: dict[str, str] = {}
    by_id = {o.order_id for o in world.orders}
    added: list[Customer] = []
    not_reserved = already = 0
    stream = rng(SEED, "sender-customers")
    for address in sorted(merged):
        if not is_reserved_address(address):
            not_reserved += 1
            continue
        if address in known:
            already += 1
            continue
        known.add(address)
        n = len(added) + 1
        key = f"S{n:05d}"
        added.append(
            Customer(
                key=key,
                # A numeric suffix in the greeting is an ungrounded number.
                name=f"{stream.choice(FIRST_NAMES)} {stream.choice(LAST_NAMES)}",
                email=address,
                phone=f"+91 98765 3{n % 10_000:04d}",
                city=stream.choice(CITIES),
                tier=stream.choice(TIERS),
                created_at=ANCHOR - timedelta(days=stream.randint(300, 600)),
            )
        )
        for order_id in merged[address]:
            if order_id in by_id and order_id not in owners:
                owners[order_id] = key
    orders = tuple(
        replace(o, customer_key=owners[o.order_id]) if o.order_id in owners else o
        for o in world.orders
    )
    overlay = SenderOverlay(
        customers=len(added),
        orders_moved=len(owners),
        skipped_not_reserved=not_reserved,
        skipped_already_customer=already,
    )
    if not added:
        return world, overlay
    return World(world.customers + tuple(added), orders, world.refunds), overlay


def build_world(seed: int = SEED, customers: int = 300) -> World:
    """Build the whole invented company; no file, no network, no clock."""
    people = _customers(seed, customers)
    orders = _orders(seed, people)
    return World(customers=people, orders=orders, refunds=_refunds(seed, orders))
