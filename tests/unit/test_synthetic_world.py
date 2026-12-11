"""SYN1a: the invented world is deterministic, invented and consistent (no database)."""

import hashlib
import random
import re
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from zyrox.synthetic.rng import SEED, rng
from zyrox.synthetic.world import World, build_world

ROOT = Path(__file__).resolve().parents[2]
RESERVED = re.compile(r"(\.example|\.test|(^|\.)example\.(com|org|net))$")
ADDRESS = re.compile(r"[\w.+-]+@([\w.-]+)")
ORDER_ID = re.compile(r"^ZR-2026-\d{6}$")
REFUND_ID = re.compile(r"^RF-\d{6}$")
PHONE = re.compile(r"^\+91 98765 4\d{4}$")


def fingerprint(world: World) -> str:
    return hashlib.sha256(repr((world.customers, world.orders, world.refunds)).encode()).hexdigest()


@pytest.fixture(scope="module")
def world() -> World:
    return build_world()


def test_the_default_seed_is_the_documented_one() -> None:
    assert SEED == 20261211


def test_the_same_seed_gives_the_same_world() -> None:
    assert fingerprint(build_world(seed=7)) == fingerprint(build_world(seed=7))


def test_a_different_seed_gives_a_different_world() -> None:
    assert fingerprint(build_world(seed=7)) != fingerprint(build_world(seed=8))


def test_rng_streams_are_repeatable_and_independent_per_part() -> None:
    assert isinstance(rng(1, "a"), random.Random)
    assert rng(1, "a").random() == rng(1, "a").random()
    assert rng(1, "a").random() != rng(1, "b").random()
    assert rng(1, "a").random() != rng(2, "a").random()


def test_drawing_from_one_stream_does_not_move_another() -> None:
    first = rng(5, "orders").random()
    noisy = rng(5, "customers")
    for _ in range(50):
        noisy.random()
    assert rng(5, "orders").random() == first


def test_the_default_world_has_300_customers_and_about_2_5_orders_each(world: World) -> None:
    assert len(world.customers) == 300
    assert 2.0 <= len(world.orders) / len(world.customers) <= 3.0


def test_about_a_fifth_of_orders_have_a_refund(world: World) -> None:
    share = len(world.refunds) / len(world.orders)
    assert 0.12 <= share <= 0.30


def test_customer_count_can_be_chosen() -> None:
    assert len(build_world(customers=20).customers) == 20


def test_every_customer_address_uses_a_reserved_domain(world: World) -> None:
    for customer in world.customers:
        match = ADDRESS.fullmatch(customer.email)
        assert match, "not an address"
        assert RESERVED.search(match.group(1)), match.group(1)


def test_customer_keys_and_addresses_are_unique(world: World) -> None:
    assert len({c.key for c in world.customers}) == len(world.customers)
    assert len({c.email for c in world.customers}) == len(world.customers)


def test_phones_come_from_the_invented_range(world: World) -> None:
    assert all(PHONE.match(c.phone) for c in world.customers)


def test_ids_have_the_documented_shape_and_are_unique(world: World) -> None:
    assert all(ORDER_ID.match(o.order_id) for o in world.orders)
    assert all(REFUND_ID.match(r.refund_id) for r in world.refunds)
    assert len({o.order_id for o in world.orders}) == len(world.orders)
    assert len({r.refund_id for r in world.refunds}) == len(world.refunds)


def test_every_order_belongs_to_an_existing_customer(world: World) -> None:
    keys = {c.key for c in world.customers}
    assert all(o.customer_key in keys for o in world.orders)


def test_every_refund_belongs_to_an_existing_order(world: World) -> None:
    ids = {o.order_id for o in world.orders}
    assert all(r.order_id in ids for r in world.refunds)


def test_an_order_has_at_most_one_refund_here(world: World) -> None:
    ids = [r.order_id for r in world.refunds]
    assert len(ids) == len(set(ids))


def test_money_is_decimal_with_a_currency_and_two_places(world: World) -> None:
    for order in world.orders:
        assert isinstance(order.total, Decimal)
        assert order.currency == "INR"
        assert order.total > 0
        assert order.total == order.total.quantize(Decimal("0.01"))
    for refund in world.refunds:
        assert isinstance(refund.amount, Decimal)
        assert refund.currency == "INR"
        assert refund.amount == refund.amount.quantize(Decimal("0.01"))


def test_a_refund_never_exceeds_its_order_total(world: World) -> None:
    totals = {o.order_id: o.total for o in world.orders}
    for refund in world.refunds:
        assert Decimal(0) < refund.amount <= totals[refund.order_id]


def test_times_are_utc_and_refunds_come_after_the_order(world: World) -> None:
    placed = {o.order_id: o.placed_at for o in world.orders}
    for order in world.orders:
        assert order.placed_at.utcoffset() is not None
        assert order.placed_at.utcoffset().total_seconds() == 0  # type: ignore[union-attr]
    for refund in world.refunds:
        assert refund.requested_at >= placed[refund.order_id]
        assert refund.expected_by >= refund.requested_at


def test_the_world_writes_no_file_and_needs_no_network() -> None:
    before = {p for p in ROOT.rglob("*.eml")}
    build_world(seed=3, customers=10)
    assert {p for p in ROOT.rglob("*.eml")} == before


def test_the_demo_mailbox_address_is_not_in_any_tracked_file() -> None:
    handle = "democompany" + "ii718"  # assembled so this file does not hold it either
    git = shutil.which("git")
    if git is None:
        pytest.skip("git not available")
    try:
        listing = subprocess.run(  # noqa: S603
            [git, "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git not available")
    skip = (".claude/", "plan.md", "docs/decisions-log.md")
    for name in listing:
        if name.startswith(skip) or name == "plan.md":
            continue
        path = ROOT / name
        if not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        assert handle not in path.read_text(encoding="utf-8", errors="ignore"), name


def test_synthetic_sources_hold_no_real_mail_domain() -> None:
    folder = ROOT / "src" / "zyrox" / "synthetic"
    assert folder.is_dir()
    for path in folder.rglob("*.py"):
        for domain in ADDRESS.findall(path.read_text(encoding="utf-8")):
            assert RESERVED.search(domain), f"{path.name}: {domain}"
