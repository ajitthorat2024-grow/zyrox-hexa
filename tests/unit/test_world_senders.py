"""Demo customers that match the synthetic mail senders: the pure `with_senders` function.

Invented addresses on reserved domains only. Spec: .claude/reports/demo-customers-plan.md.
"""

import dataclasses

import pytest

from zyrox.synthetic.world import (
    Customer,
    SenderOverlay,
    build_world,
    is_reserved_address,
    with_senders,
)

SEED = 4242


@pytest.mark.parametrize(
    "address",
    ["a@x.example", "a@mail.example.test", "a@example.com", "a@foo.invalid", "a@box.localhost"],
)
def test_reserved_addresses_are_recognised(address: str) -> None:
    assert is_reserved_address(address) is True


@pytest.mark.parametrize(
    "address",
    ["a@corp.alt", "a@bad-example.alt", "a@example.com.evil.alt", "", "a@b@c.example", "nobody"],
)
def test_non_reserved_or_malformed_addresses_are_refused(address: str) -> None:
    assert is_reserved_address(address) is False


def _sender_customers(world_customers: tuple[Customer, ...]) -> list[Customer]:
    return [c for c in world_customers if c.key.startswith("S")]


def test_each_reserved_sender_gets_one_customer_with_that_email_and_others_are_counted() -> None:
    world = build_world(seed=SEED)
    new, overlay = with_senders(
        world,
        {
            "Bina.Test@Box-1.example": [],
            "chandra@box-2.example": [],
            "someone@corp.alt": [],
        },
    )
    added = _sender_customers(new.customers)
    assert sorted(c.email for c in added) == ["bina.test@box-1.example", "chandra@box-2.example"]
    assert len(new.customers) == len(world.customers) + 2
    assert overlay.customers == 2
    assert overlay.skipped_not_reserved == 1
    assert overlay.skipped_already_customer == 0
    assert all(c.email != "someone@corp.alt" for c in new.customers)


def test_sender_customers_keep_their_phone_clear_of_the_original_range() -> None:
    world = build_world(seed=SEED)
    new, _ = with_senders(world, {"a@box-1.example": [], "b@box-1.example": []})
    originals = {c.phone for c in world.customers}
    for customer in _sender_customers(new.customers):
        assert customer.phone not in originals
        assert not customer.phone.startswith("+91 98765 4")
    assert len({c.key for c in new.customers}) == len(new.customers)


def test_an_existing_order_id_moves_to_the_sender_and_unknown_ids_change_nothing() -> None:
    world = build_world(seed=SEED)
    target = world.orders[0]
    new, overlay = with_senders(world, {"mover@box-1.example": [target.order_id, "ZR-2026-999999"]})
    (customer,) = _sender_customers(new.customers)
    moved = {o.order_id: o for o in new.orders}
    assert moved[target.order_id].customer_key == customer.key
    assert overlay.orders_moved == 1
    assert len(new.orders) == len(world.orders)
    assert "ZR-2026-999999" not in moved
    others = {o.order_id: o for o in world.orders if o.order_id != target.order_id}
    assert all(moved[i] == o for i, o in others.items())
    # only the owner changed on the moved order
    assert dataclasses.replace(moved[target.order_id], customer_key=target.customer_key) == target


def test_a_sender_with_no_existing_order_still_gets_a_customer_with_no_orders() -> None:
    world = build_world(seed=SEED)
    new, overlay = with_senders(world, {"quiet@box-1.example": ["ZR-2026-999999"]})
    (customer,) = _sender_customers(new.customers)
    assert [o for o in new.orders if o.customer_key == customer.key] == []
    assert overlay.customers == 1
    assert overlay.orders_moved == 0
    assert new.orders == world.orders


def test_two_senders_quoting_the_same_order_the_first_in_sorted_order_gets_it() -> None:
    world = build_world(seed=SEED)
    order_id = world.orders[3].order_id
    senders = {"zed@box-1.example": [order_id], "amy@box-1.example": [order_id]}
    first, overlay = with_senders(world, senders)
    owner = next(o.customer_key for o in first.orders if o.order_id == order_id)
    by_key = {c.key: c.email for c in first.customers}
    assert by_key[owner] == "amy@box-1.example"
    assert overlay.orders_moved == 1
    for _ in range(3):
        again, _ = with_senders(world, dict(reversed(list(senders.items()))))
        assert again == first


def test_a_sender_who_is_already_a_customer_is_skipped_and_counted() -> None:
    world = build_world(seed=SEED)
    existing = world.customers[0].email
    new, overlay = with_senders(world, {existing.upper(): [world.orders[0].order_id]})
    assert overlay.skipped_already_customer == 1
    assert overlay.customers == 0
    assert overlay.orders_moved == 0
    assert [c.email for c in new.customers].count(existing) == 1
    assert new == world


def test_the_same_input_gives_an_equal_world_and_the_original_is_not_changed() -> None:
    world = build_world(seed=SEED)
    before = build_world(seed=SEED)
    senders = {"a@box-1.example": [world.orders[1].order_id], "b@box-2.example": []}
    one, overlay_one = with_senders(world, senders)
    two, overlay_two = with_senders(world, senders)
    assert one == two
    assert overlay_one == overlay_two
    assert world == before
    with pytest.raises(dataclasses.FrozenInstanceError):
        overlay_one.customers = 0  # type: ignore[misc]


def test_no_overlay_field_holds_an_address() -> None:
    world = build_world(seed=SEED)
    _, overlay = with_senders(world, {"a@box-1.example": [], "x@corp.alt": []})
    assert isinstance(overlay, SenderOverlay)
    for field in dataclasses.fields(overlay):
        value = getattr(overlay, field.name)
        assert isinstance(value, int)
        assert "@" not in str(value)


def test_no_senders_means_no_change() -> None:
    world = build_world(seed=SEED)
    new, overlay = with_senders(world, {})
    assert new == world
    assert (overlay.customers, overlay.orders_moved) == (0, 0)
