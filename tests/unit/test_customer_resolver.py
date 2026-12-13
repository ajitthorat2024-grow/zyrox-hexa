"""M4.5b: the identity resolver and the ownership check G6a (Developer Guide 9.8, ADR-0023).

Interface assumed (the coder must match, or tell QA): `zyrox.customer.resolver.resolve(connector, *,
sender_email, entities, body) -> Match`, `Match(ref: str | None, method: "email"|"order_id"|"phone"|
"none", owner_verified: bool)` and nothing else. `entities` are `zyrox.classify.entities.Entity`.
A connector error is not caught: it propagates so the job can retry (never "none").
"""

import re

import psycopg
import pytest

from tests.fakes.customer import FakeCustomerSystem, a_small_world, private_values
from zyrox.classify.entities import Entity
from zyrox.customer.resolver import Match, resolve

ORDER = [Entity("order_id", "ZR-2026-009001")]


def run(
    system: FakeCustomerSystem,
    sender: str,
    body: str = "Please help me.",
    entities: list[Entity] | None = None,
) -> Match:
    return resolve(system, sender_email=sender, entities=entities or [], body=body)


def test_an_email_that_matches_one_record_is_the_verified_owner() -> None:
    match = run(a_small_world(), "asha.rao@mail-1.example")
    assert (match.ref, match.method, match.owner_verified) == ("C90001", "email", True)


def test_the_email_match_ignores_case() -> None:
    match = run(a_small_world(), "Asha.Rao@MAIL-1.example")
    assert (match.ref, match.method, match.owner_verified) == ("C90001", "email", True)


def test_a_verified_email_match_asks_for_nothing_else() -> None:
    system = a_small_world()
    run(system, "asha.rao@mail-1.example", "my phone is 98765 40002", ORDER)
    assert system.lookups("order") == 0
    assert system.lookups("phone") == 0


def test_two_customers_sharing_the_sender_email_is_no_match() -> None:
    match = run(a_small_world(), "shared@mail-3.example")
    assert (match.ref, match.method, match.owner_verified) == (None, "none", False)


def test_two_customers_sharing_the_email_is_no_match_even_with_an_order_id_in_the_mail() -> None:
    match = run(
        a_small_world(),
        "shared@mail-3.example",
        "call me 98765 40003",
        [Entity("order_id", "ZR-2026-009003")],
    )
    assert (match.ref, match.method, match.owner_verified) == (None, "none", False)


def test_an_unknown_sender_quoting_an_existing_order_matches_but_is_never_verified() -> None:
    match = run(a_small_world(), "stranger@mail-9.example", entities=ORDER)
    assert (match.ref, match.method, match.owner_verified) == ("C90001", "order_id", False)


def test_a_different_sender_than_the_record_email_is_never_verified_by_order_id() -> None:
    match = run(a_small_world(), "bina.das@mail-2.example.other", entities=ORDER)
    assert match.method == "order_id"
    assert match.owner_verified is False


def test_an_order_id_that_does_not_exist_is_no_match() -> None:
    match = run(
        a_small_world(), "stranger@mail-9.example", entities=[Entity("order_id", "ZR-2026-000000")]
    )
    assert (match.ref, match.method, match.owner_verified) == (None, "none", False)


def test_only_order_id_entities_are_used_as_order_ids() -> None:
    system = a_small_world()
    match = run(system, "stranger@mail-9.example", entities=[Entity("amount", "2450.00")])
    assert match.method == "none"
    assert system.lookups("order") == 0


@pytest.mark.parametrize(
    "text",
    [
        "call me on 98765 40002",
        "my number is +91 98765 40002 thanks",
        "reach me: +91-9876540002",
        "mobile 09876540002",
        "9876540002",
        "whatsapp 91 98765-40002 please",
    ],
)
def test_a_phone_number_found_in_the_mail_matches_but_is_never_verified(text: str) -> None:
    match = run(a_small_world(), "stranger@mail-9.example", text)
    assert (match.ref, match.method, match.owner_verified) == ("C90002", "phone", False)


def test_a_phone_matching_nobody_is_no_match() -> None:
    match = run(a_small_world(), "stranger@mail-9.example", "call 98765 49999")
    assert (match.ref, match.method, match.owner_verified) == (None, "none", False)


def test_a_phone_shared_by_two_customers_is_no_match() -> None:
    match = run(a_small_world(), "stranger@mail-9.example", "call 98765 40009")
    assert (match.ref, match.method, match.owner_verified) == (None, "none", False)


@pytest.mark.parametrize(
    "text", ["ticket 5123456789", "12345", "order 123456789012345678", "no number"]
)
def test_text_that_is_not_an_indian_mobile_number_is_never_looked_up(text: str) -> None:
    system = a_small_world()
    assert run(system, "stranger@mail-9.example", text).method == "none"
    assert system.lookups("phone") == 0


def test_the_order_id_is_tried_before_the_phone() -> None:
    match = run(a_small_world(), "stranger@mail-9.example", "call 98765 40002", ORDER)
    assert (match.ref, match.method) == ("C90001", "order_id")


def test_the_phone_is_used_when_the_order_id_is_unknown() -> None:
    match = run(
        a_small_world(),
        "stranger@mail-9.example",
        "call 98765 40002",
        [Entity("order_id", "ZR-2026-000000")],
    )
    assert (match.ref, match.method, match.owner_verified) == ("C90002", "phone", False)


@pytest.mark.parametrize(
    "sender",
    ["x' or '1'='1", "a@x.test'; drop table retail.customers; --", "%", "_", "", "not an address"],
)
def test_a_hostile_or_empty_sender_finds_nobody(sender: str) -> None:
    assert run(a_small_world(), sender).method == "none"


def test_the_result_carries_ids_and_the_method_only() -> None:
    assert set(Match.model_fields) == {"ref", "method", "owner_verified"}
    match = run(a_small_world(), "asha.rao@mail-1.example")
    dumped = repr(match.model_dump())
    for value in private_values(a_small_world()):
        assert str(value) not in dumped


def test_a_phone_read_from_the_mail_is_not_in_the_result() -> None:
    entities = list(ORDER)
    match = run(a_small_world(), "stranger@mail-9.example", "call 98765 40002", entities)
    assert "9876540002" not in repr(match.model_dump())
    assert entities == ORDER  # the resolver does not add a phone to the entities it was given


def test_a_customer_system_error_is_raised_not_turned_into_no_match() -> None:
    system = a_small_world()
    system.error = psycopg.OperationalError("connection refused")
    with pytest.raises(psycopg.OperationalError):
        run(system, "asha.rao@mail-1.example")


def test_no_customer_value_reaches_the_logs(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    caplog.set_level(logging.DEBUG)
    system = a_small_world()
    run(system, "asha.rao@mail-1.example")
    run(system, "stranger@mail-9.example", "call 98765 40002", ORDER)
    run(system, "shared@mail-3.example")
    logged = caplog.text
    for value in private_values(system):
        assert str(value) not in logged
    assert not re.search(r"98765[\s-]?\d{5}", logged)
