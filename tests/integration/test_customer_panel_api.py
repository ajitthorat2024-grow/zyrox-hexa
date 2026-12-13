# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""M4.5c: the `customer` field of GET /api/v1/messages/{id} (ADR-0023, Guide 9.8, plan PR c).

States of `customer` (strings are exact, the dashboard shows `display` as it is):
- matched and verified: `display` is the live-fetched name, `match_method`, `owner_verified: true`,
  `summary` (mentions the refund id), `refund: {refund_id, amount, currency, status, expected_by}`.
- matched but unverified (order id or phone): `display` "Possible match, not verified",
  `summary` "", `refund` null, no name, phone, amount; the customer system is not even asked.
- no match: `display` "No match", `id` null, `match_method` "none".
- customer system down or secret missing: HTTP 200, `display` "Customer system unavailable",
  `refund` null, never stale data (not from the cache after 5 minutes either).
- no link row (no active source, or the job has not run): `customer` is null.

Privacy rule (confirmed by Ajit for the POC; revisit before the first real client): any
signed-in role of the tenant already sees the mail body, so every role sees the matched fields
of its own tenant. These tests lock that rule; if it is restricted, they must fail and be
changed on purpose.
"""

import json
import logging
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from sqlalchemy import Engine, text

from tests.fakes.customer import FakeCustomerSystem, a_small_world, person, private_values
from tests.integration.customer_helpers import add_source
from tests.integration.customer_panel_helpers import (
    API,
    ASHA,
    Rig,
    Wiring,
    customer_of,
    linked_message,
    make_rig,  # noqa: F401  (fixture)
    wiring,  # noqa: F401  (fixture)
)
from tests.integration.test_classify import api_uses_the_test_bucket  # noqa: F401  (autouse)
from zyrox.common.storage import ObjectStore

REF = "env:INVENTED_PANEL_REF_A"  # a reference, never a value
Make = Callable[..., Rig]


def active_rig(
    make_rig: Make,
    owner: Engine,
    wiring: Wiring,
    system: FakeCustomerSystem | None = None,
    role: str = "agent",
) -> tuple[Rig, Any]:
    rig = make_rig(role)
    source = add_source(owner, rig.tenant, status="active", secret_ref=REF)
    wiring.systems[REF] = system or a_small_world()
    return rig, source


def test_a_verified_match_shows_the_live_fetched_name_and_refund(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring
) -> None:
    rig, source = active_rig(make_rig, owner_engine, wiring)
    message = linked_message(app_engine, owner_engine, store, rig, source)
    customer = customer_of(rig, message)
    assert customer is not None
    assert "Asha Rao" in customer["display"]
    assert customer["id"] == "C90001"
    assert customer["match_method"] == "email"
    assert customer["owner_verified"] is True
    assert "RF-009001" in customer["summary"]
    refund = customer["refund"]
    assert refund["refund_id"] == "RF-009001"
    assert Decimal(str(refund["amount"])) == Decimal("1234.50")
    assert (refund["currency"], refund["status"]) == ("INR", "pending")
    assert refund["expected_by"].startswith("2026-12-09")


def test_the_name_comes_from_the_customer_system_not_from_our_database(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring
) -> None:
    system = a_small_world()
    rig, source = active_rig(make_rig, owner_engine, wiring, system)
    message = linked_message(app_engine, owner_engine, store, rig, source)
    assert "Asha Rao" in (customer_of(rig, message) or {})["display"]
    wiring.clock.advance(301)  # the cache has expired: a changed record must show up
    system.customers[0] = person("C90001", ASHA, "+91 98765 40001", "Asha Renamed")
    assert "Asha Renamed" in (customer_of(rig, message) or {})["display"]


def test_an_order_id_match_is_not_verified_and_shows_no_record_fields(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring
) -> None:
    system = a_small_world()
    rig, source = active_rig(make_rig, owner_engine, wiring, system)
    message = linked_message(
        app_engine, owner_engine, store, rig, source,
        sender="stranger@mail-9.example", method="order_id", ref="C90002", verified=False,
    )  # fmt: skip
    customer = customer_of(rig, message)
    assert customer is not None
    assert customer["display"] == "Possible match, not verified"
    assert customer["match_method"] == "order_id"
    assert customer["owner_verified"] is False
    assert customer["summary"] == ""
    assert customer.get("refund") is None
    dumped = json.dumps(customer)
    for value in private_values(system):
        assert str(value) not in dumped
    assert system.calls == []  # not even fetched: the panel has nothing it may show


def test_a_phone_match_is_not_verified_and_shows_no_record_fields(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring
) -> None:
    system = a_small_world()
    rig, source = active_rig(make_rig, owner_engine, wiring, system)
    message = linked_message(
        app_engine, owner_engine, store, rig, source,
        sender="stranger@mail-9.example", method="phone", ref="C90001", verified=False,
    )  # fmt: skip
    customer = customer_of(rig, message)
    assert customer is not None
    assert customer["display"] == "Possible match, not verified"
    assert customer["owner_verified"] is False
    assert customer.get("refund") is None
    for value in private_values(system):
        assert str(value) not in json.dumps(customer)


def test_no_match_is_shown_as_no_match(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring
) -> None:
    rig, source = active_rig(make_rig, owner_engine, wiring)
    message = linked_message(
        app_engine, owner_engine, store, rig, source,
        sender="new.person@mail-9.example", method="none", ref=None, verified=False,
    )  # fmt: skip
    customer = customer_of(rig, message)
    assert customer is not None
    assert customer["display"] == "No match"
    assert customer["id"] is None
    assert customer["match_method"] == "none"
    assert customer.get("refund") is None


@pytest.mark.parametrize("failure", ["down", "secret_missing"])
def test_an_unreachable_customer_system_says_so_and_is_never_a_500(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring,
    failure: str,
) -> None:  # fmt: skip
    system = a_small_world()
    rig, source = active_rig(make_rig, owner_engine, wiring, system)
    message = linked_message(app_engine, owner_engine, store, rig, source)
    if failure == "down":
        system.error = psycopg.OperationalError("connection refused")
    else:
        wiring.open_error = OSError("secret file not found")
    response = rig.client.get(f"{API}/messages/{message}")
    assert response.status_code == 200
    customer = response.json()["customer"]
    assert customer["display"] == "Customer system unavailable"
    assert customer.get("refund") is None
    for value in private_values(a_small_world()):
        assert str(value) not in json.dumps(customer)
    assert response.json()["body_text"]  # the rest of the page still works


def test_old_data_is_never_shown_when_the_system_goes_down_after_the_cache_expires(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring
) -> None:
    system = a_small_world()
    rig, source = active_rig(make_rig, owner_engine, wiring, system)
    message = linked_message(app_engine, owner_engine, store, rig, source)
    assert "Asha Rao" in (customer_of(rig, message) or {})["display"]
    system.error = psycopg.OperationalError("connection refused")
    wiring.clock.advance(60)  # inside 5 minutes: the cached answer is still fresh
    assert "Asha Rao" in (customer_of(rig, message) or {})["display"]
    wiring.clock.advance(300)  # now past 5 minutes
    customer = customer_of(rig, message)
    assert customer is not None
    assert customer["display"] == "Customer system unavailable"
    assert "Asha" not in json.dumps(customer)
    assert customer.get("refund") is None


def test_a_message_with_no_link_and_no_source_has_no_customer_field(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring
) -> None:
    from tests.integration.customer_job_helpers import new_mail

    rig = make_rig("agent")
    message = new_mail(app_engine, owner_engine, store, rig.account, ASHA)
    assert customer_of(rig, message) is None
    assert wiring.opened == []  # nothing to open


def test_an_active_source_but_no_link_yet_has_no_customer_field(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring
) -> None:
    from tests.integration.customer_job_helpers import new_mail

    rig, _ = active_rig(make_rig, owner_engine, wiring)
    message = new_mail(app_engine, owner_engine, store, rig.account, ASHA)
    assert customer_of(rig, message) is None
    assert wiring.opened == []


def test_a_second_view_inside_five_minutes_does_not_ask_the_customer_system_again(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring
) -> None:
    system = a_small_world()
    rig, source = active_rig(make_rig, owner_engine, wiring, system)
    message = linked_message(app_engine, owner_engine, store, rig, source)
    customer_of(rig, message)
    first = len(system.calls)
    assert first > 0  # fields are fetched live, not read from our database
    wiring.clock.advance(120)
    customer_of(rig, message)
    assert len(system.calls) == first
    wiring.clock.advance(181)  # 301 seconds since the first view
    customer_of(rig, message)
    assert len(system.calls) > first


def test_the_connection_is_closed_after_each_view(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring
) -> None:
    system = a_small_world()
    rig, source = active_rig(make_rig, owner_engine, wiring, system)
    message = linked_message(app_engine, owner_engine, store, rig, source)
    customer_of(rig, message)
    assert system.closed is True


@pytest.mark.parametrize("role", ["admin", "supervisor", "agent", "reviewer"])
def test_any_signed_in_role_of_the_tenant_sees_the_matched_fields(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring,
    role: str,
) -> None:  # fmt: skip
    # Pending-Ajit default (see the module note): same visibility as the mail body.
    rig, source = active_rig(make_rig, owner_engine, wiring, role=role)
    message = linked_message(app_engine, owner_engine, store, rig, source)
    customer = customer_of(rig, message)
    assert customer is not None
    assert "Asha Rao" in customer["display"]
    assert customer["refund"]["refund_id"] == "RF-009001"


def test_the_customer_fields_are_never_stored_logged_or_put_in_audit(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    make_rig: Make,
    wiring: Wiring,
    caplog: pytest.LogCaptureFixture,
) -> None:
    system = a_small_world()
    rig, source = active_rig(make_rig, owner_engine, wiring, system)
    message = linked_message(app_engine, owner_engine, store, rig, source)
    with owner_engine.connect() as c:
        before = c.execute(
            text("select * from customer_links where message_id = :m"), {"m": message}
        ).one()
    with caplog.at_level(logging.DEBUG):
        assert customer_of(rig, message) is not None
        system.error = psycopg.OperationalError("down")
        wiring.clock.advance(301)
        customer_of(rig, message)
    with owner_engine.connect() as c:
        after = c.execute(
            text("select * from customer_links where message_id = :m"), {"m": message}
        ).one()
        stored = str(
            c.execute(
                text("select * from audit_events where tenant_id = :t"), {"t": rig.tenant}
            ).all()
        ) + str(c.execute(text("select * from jobs where tenant_id = :t"), {"t": rig.tenant}).all())
    assert tuple(before) == tuple(after)  # viewing wrote nothing to the link
    names = {c.lower() for c in (n for n in private_values(a_small_world()) if "@" not in str(n))}
    for value in private_values(a_small_world()):
        needle = str(value)
        assert needle not in stored
        assert needle not in caplog.text
    assert not any(n in stored.lower() for n in names)


def test_another_tenant_cannot_open_the_message_and_never_gets_cached_data(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, make_rig: Make, wiring: Wiring
) -> None:
    rig_a, source_a = active_rig(make_rig, owner_engine, wiring)
    message_a = linked_message(app_engine, owner_engine, store, rig_a, source_a)
    assert "Asha Rao" in (customer_of(rig_a, message_a) or {})["display"]  # now cached

    rig_b = make_rig("agent")
    ref_b = "env:INVENTED_PANEL_REF_B"
    source_b = add_source(owner_engine, rig_b.tenant, status="active", secret_ref=ref_b)
    other = FakeCustomerSystem(
        [person("B0001", ASHA, None, "Bea Other")]
    )  # same email, other client
    wiring.systems[ref_b] = other
    message_b = linked_message(app_engine, owner_engine, store, rig_b, source_b, ref="B0001")

    assert rig_b.client.get(f"{API}/messages/{message_a}").status_code == 404
    customer_b = customer_of(rig_b, message_b)
    assert customer_b is not None
    assert "Bea Other" in customer_b["display"]
    assert "Asha" not in json.dumps(customer_b)
    assert len(other.calls) > 0  # asked its own system, not served from A's cache
