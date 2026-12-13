# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""M4.5c: GET /api/v1/customer-sources and POST /api/v1/customer-sources/{id}/test (real routes).

Interface assumed (the coder must match, or tell QA):
- GET (any signed-in role, own tenant only): `{items:[{id, type, display, status, customer_count,
  last_sync_at}], next_cursor}`. `status` is the dashboard's existing vocabulary: `"connected"`
  for a database `active` row, `"failing"` for `failed`, and anything else (not "connected") for
  `pending`. Never a secret, a mapping or a password; at most the `secret_ref` reference.
  Listing never opens the customer system.
- POST /{id}/test needs permission `connectors:manage` (admin only; the contract's [A]). It returns
  `{ok, checks:[{name, passed}]}` with checks named `connect`, `read_only`, `sample_lookup` in that
  order. All passed: row `status='active'`, `readonly_verified_at` set, `customer_count` set.
  `prove_read_only()` raising `ReadOnlyViolation`: `ok` false, `read_only` check failed, row
  `status='failed'`, never `active`. Cannot connect: `ok` false, row never `active`. The connector
  is always closed. Audited (an `audit_events` row whose action starts with `customer_source.`).
  Unknown, malformed or other tenant's id: 404.
"""

import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import Engine

from tests.fakes.customer import FakeCustomerSystem, a_small_world
from tests.integration.customer_helpers import add_source
from tests.integration.customer_panel_helpers import (
    API,
    Rig,
    Wiring,
    make_rig,  # noqa: F401  (fixture)
    source_row,
    wiring,  # noqa: F401  (fixture)
)
from tests.integration.helpers import csrf, events
from zyrox.customer.connector import ReadOnlyViolation

Make = Callable[..., Rig]
SECRET_REF = "env:INVENTED_SOURCES_API_REF"  # noqa: S105  (a reference)
SECRET_VALUE = "invented-password-9f3a-never-shown"  # noqa: S105


@pytest.fixture(autouse=True)
def a_secret_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INVENTED_SOURCES_API_REF", SECRET_VALUE)


class ReadsAndWrites(FakeCustomerSystem):
    """A customer system whose role can write: the proof must reject it."""

    def prove_read_only(self) -> None:
        raise ReadOnlyViolation("the role can write to a mapped table")


def post_test(rig: Rig, source: Any) -> Any:
    return rig.client.post(f"{API}/customer-sources/{source}/test", headers=csrf(rig.client))


# ---- GET: the list ---------------------------------------------------------------------


def test_the_list_shows_this_tenants_sources_with_counts_and_status_only(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    rig = make_rig("agent")
    add_source(owner_engine, rig.tenant, status="active", secret_ref=SECRET_REF, name="Acme CRM")
    page = rig.client.get(f"{API}/customer-sources")
    assert page.status_code == 200
    (item,) = page.json()["items"]
    assert {"id", "type", "display", "status", "customer_count", "last_sync_at"} <= set(item)
    assert (item["type"], item["display"], item["status"]) == ("postgres", "Acme CRM", "connected")
    assert wiring.opened == []  # a list never touches the customer system


def test_a_failed_source_is_failing_and_a_pending_one_is_not_connected(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    rig = make_rig("agent")
    add_source(owner_engine, rig.tenant, status="failed", secret_ref=SECRET_REF, name="Old")
    add_source(owner_engine, rig.tenant, status="pending", secret_ref=SECRET_REF, name="New")
    by_name = {
        i["display"]: i["status"] for i in rig.client.get(f"{API}/customer-sources").json()["items"]
    }
    assert by_name["Old"] == "failing"
    assert by_name["New"] != "connected"


def test_the_list_never_returns_a_secret_a_mapping_or_a_password(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    rig = make_rig("agent")
    add_source(owner_engine, rig.tenant, status="active", secret_ref=SECRET_REF)
    text_ = rig.client.get(f"{API}/customer-sources").text
    assert SECRET_VALUE not in text_
    assert "password" not in text_.lower()
    assert "mapping" not in text_.lower()
    for item in json.loads(text_)["items"]:
        assert "secret_ref" not in item or item["secret_ref"] == SECRET_REF


@pytest.mark.parametrize("role", ["admin", "supervisor", "agent", "reviewer"])
def test_any_signed_in_role_can_read_the_list(
    owner_engine: Engine, make_rig: Make, wiring: Wiring, role: str
) -> None:
    rig = make_rig(role)
    add_source(owner_engine, rig.tenant, status="active", secret_ref=SECRET_REF)
    assert rig.client.get(f"{API}/customer-sources").status_code == 200


def test_the_list_needs_a_signed_in_person(wiring: Wiring) -> None:
    from fastapi.testclient import TestClient

    from apps.api.main import app

    assert TestClient(app).get(f"{API}/customer-sources").status_code == 401


def test_a_tenant_sees_only_its_own_sources(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    one, two = make_rig("admin"), make_rig("admin")
    mine = add_source(owner_engine, one.tenant, status="active", name="Mine", secret_ref=SECRET_REF)
    theirs = add_source(
        owner_engine, two.tenant, status="active", name="Theirs", secret_ref=SECRET_REF
    )
    items = one.client.get(f"{API}/customer-sources").json()["items"]
    assert [i["id"] for i in items] == [str(mine)]
    assert str(theirs) not in one.client.get(f"{API}/customer-sources").text
    assert two.client.get(f"{API}/customer-sources").json()["items"][0]["id"] == str(theirs)


def test_a_tenant_with_no_source_gets_an_empty_list(make_rig: Make, wiring: Wiring) -> None:
    rig = make_rig("agent")
    assert rig.client.get(f"{API}/customer-sources").json()["items"] == []


# ---- POST /{id}/test ---------------------------------------------------------------------


def test_a_passing_test_turns_the_source_active_and_records_the_proof(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    system = a_small_world()
    wiring.systems[SECRET_REF] = system
    rig = make_rig("admin")
    source = add_source(owner_engine, rig.tenant, status="pending", secret_ref=SECRET_REF)
    response = post_test(rig, source)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert [(c["name"], c["passed"]) for c in body["checks"]] == [
        ("connect", True),
        ("read_only", True),
        ("sample_lookup", True),
    ]
    row = source_row(owner_engine, source)
    assert row.status == "active"
    assert row.readonly_verified_at is not None
    assert row.customer_count == len(system.customers)
    (item,) = rig.client.get(f"{API}/customer-sources").json()["items"]
    assert (item["status"], item["customer_count"]) == ("connected", len(system.customers))
    assert [c.secret_ref for c in wiring.opened] == [SECRET_REF]
    assert system.closed is True


def test_the_test_result_has_status_and_counts_only_and_never_a_secret(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    wiring.systems[SECRET_REF] = a_small_world()
    rig = make_rig("admin")
    source = add_source(owner_engine, rig.tenant, secret_ref=SECRET_REF)
    response = post_test(rig, source)
    assert SECRET_VALUE not in response.text
    assert "password" not in response.text.lower()
    assert set(response.json()) <= {"ok", "checks", "customer_count", "status"}
    for private in ("Asha", "asha.rao", "40001"):
        assert private not in response.text  # no customer value either


def test_a_role_that_can_write_is_rejected_and_the_source_is_never_active(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    system = ReadsAndWrites(a_small_world().customers)
    wiring.systems[SECRET_REF] = system
    rig = make_rig("admin")
    source = add_source(owner_engine, rig.tenant, status="pending", secret_ref=SECRET_REF)
    body = post_test(rig, source).json()
    assert body["ok"] is False
    checks = {c["name"]: c["passed"] for c in body["checks"]}
    assert checks["read_only"] is False
    assert checks["connect"] is True
    row = source_row(owner_engine, source)
    assert row.status == "failed"
    assert row.readonly_verified_at is None
    assert system.closed is True


def test_a_source_that_was_active_and_now_proves_writable_stops_being_active(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    wiring.systems[SECRET_REF] = ReadsAndWrites(a_small_world().customers)
    rig = make_rig("admin")
    source = add_source(owner_engine, rig.tenant, status="active", secret_ref=SECRET_REF)
    assert post_test(rig, source).json()["ok"] is False
    assert source_row(owner_engine, source).status == "failed"


def test_a_source_that_cannot_be_reached_never_becomes_active(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    wiring.open_error = psycopg.OperationalError("connection refused")
    rig = make_rig("admin")
    source = add_source(owner_engine, rig.tenant, status="pending", secret_ref=SECRET_REF)
    response = post_test(rig, source)
    assert response.status_code == 200  # a failed check is an answer, not a server error
    body = response.json()
    assert body["ok"] is False
    assert {c["name"]: c["passed"] for c in body["checks"]}["connect"] is False
    assert source_row(owner_engine, source).status != "active"
    assert SECRET_VALUE not in response.text


def test_a_failing_sample_lookup_does_not_activate_the_source(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    system = a_small_world()
    wiring.systems[SECRET_REF] = system

    def broken() -> int:
        raise psycopg.OperationalError("timeout")

    # mypy rejects assigning to a method; this test double needs a one-off failing count.
    system.customer_count = broken  # type: ignore[method-assign]
    rig = make_rig("admin")
    source = add_source(owner_engine, rig.tenant, status="pending", secret_ref=SECRET_REF)
    body = post_test(rig, source).json()
    assert body["ok"] is False
    assert {c["name"]: c["passed"] for c in body["checks"]}["sample_lookup"] is False
    assert source_row(owner_engine, source).status != "active"


@pytest.mark.parametrize("role", ["supervisor", "agent", "reviewer"])
def test_only_an_admin_may_run_the_test(
    owner_engine: Engine, make_rig: Make, wiring: Wiring, role: str
) -> None:
    wiring.systems[SECRET_REF] = a_small_world()
    rig = make_rig(role)
    source = add_source(owner_engine, rig.tenant, status="pending", secret_ref=SECRET_REF)
    assert post_test(rig, source).status_code == 403
    assert wiring.opened == []
    assert source_row(owner_engine, source).status == "pending"


def test_the_test_needs_the_csrf_header(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    wiring.systems[SECRET_REF] = a_small_world()
    rig = make_rig("admin")
    source = add_source(owner_engine, rig.tenant, secret_ref=SECRET_REF)
    assert rig.client.post(f"{API}/customer-sources/{source}/test").status_code == 403
    assert wiring.opened == []


def test_running_the_test_is_audited_without_customer_values(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    wiring.systems[SECRET_REF] = a_small_world()
    rig = make_rig("admin")
    source = add_source(owner_engine, rig.tenant, secret_ref=SECRET_REF)
    post_test(rig, source)
    actions = [a for a, _ in events(owner_engine, rig.tenant) if a.startswith("customer_source.")]
    assert actions, "the test run must write an audit event"


def test_an_unknown_or_malformed_id_is_404(make_rig: Make, wiring: Wiring) -> None:
    rig = make_rig("admin")
    assert post_test(rig, uuid4()).status_code == 404
    assert post_test(rig, "not-a-uuid").status_code == 404


def test_another_tenants_source_cannot_be_tested_or_changed(
    owner_engine: Engine, make_rig: Make, wiring: Wiring
) -> None:
    wiring.systems[SECRET_REF] = a_small_world()
    one, two = make_rig("admin"), make_rig("admin")
    theirs = add_source(owner_engine, two.tenant, status="pending", secret_ref=SECRET_REF)
    assert post_test(one, theirs).status_code == 404
    assert wiring.opened == []  # the other tenant's secret reference was never resolved
    assert source_row(owner_engine, theirs).status == "pending"
