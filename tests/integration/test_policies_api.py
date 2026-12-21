# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 8 (.claude/reports/plan-pr8-policies-read.md): GET /policies/current is real.

Spec: docs/03-api-contract.md (Settings, S10), ADR-0025, ADR-0028. Defaults taken (a later change
shows up as a failing test):
- The tenant's active `policies` row is shown. With no row, the answer is policies/default.yaml
  as version 1, held in memory: a GET writes nothing.
- Money is a JSON string (Decimal), never a float. A missing min_confidence is shown as 1.0.
- Each sensitive topic not already in `topics` is appended as a `person` rule, min_confidence 1.0.
- Any signed-in role may read; no session is 401. `pending` is null until proposals exist.
- `auto_send` never appears. No log line carries personal data.
"""

import json
import logging
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.helpers import API, Person, sign_in_fully

Make = Callable[..., tuple[Person, TestClient]]
URL = f"{API}/policies/current"


@pytest.fixture
def desk(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Make]:
    tenants: list[UUID] = []

    def make(role: str = "admin") -> tuple[Person, TestClient]:
        person = make_person(role=role)
        tenants.append(person.tenant_id)
        client = TestClient(app)
        sign_in_fully(client, person)
        return person, client

    yield make
    # policies reference the tenant, so they go before make_person removes the tenant
    with owner_engine.begin() as c:
        c.execute(text("delete from policies where tenant_id = any(:t)"), {"t": tenants})


def put_policy(
    owner: Engine, tenant: UUID, version: int, doc: dict[str, Any], *, active: bool
) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into policies (tenant_id, version, doc, active)"
                " values (:t, :v, cast(:d as jsonb), :a)"
            ),
            {"t": tenant, "v": version, "d": json.dumps(doc), "a": active},
        )


def count(owner: Engine, tenant: UUID) -> int:
    with owner.connect() as c:
        return int(
            c.execute(
                text("select count(*) from policies where tenant_id = :t"), {"t": tenant}
            ).scalar_one()
        )


def by_topic(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {t["topic"]: t for t in body["topics"]}


# ---- 1, 2: no row -> file defaults as v1, nothing written ---------------------------------


def test_a_tenant_with_no_policy_row_gets_the_file_defaults_as_version_1(desk: Make) -> None:
    _, client = desk("admin")
    response = client.get(URL)
    assert response.status_code == 200, response.text
    assert response.headers.get("X-Trace-Id")
    body = response.json()
    assert body["version"] == 1
    assert body["pending"] is None
    refunds = by_topic(body)["Refunds"]
    assert refunds["mode"] == "draft"
    assert refunds["min_confidence"] == 0.85
    assert refunds["max_amount"] == {"amount": "25000", "currency": "INR"}
    orders = by_topic(body)["Orders"]
    assert orders["mode"] == "draft" and orders["max_amount"] is None


def test_reading_with_no_row_writes_nothing(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    assert count(owner_engine, person.tenant_id) == 0
    assert client.get(URL).status_code == 200
    assert client.get(URL).status_code == 200
    assert count(owner_engine, person.tenant_id) == 0


# ---- 3: active version wins ---------------------------------------------------------------


def test_the_active_version_is_shown_not_an_inactive_one(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    old = {
        "version": 2,
        "currency": "INR",
        "sensitive_topics": [],
        "topics": {"OldRule": {"mode": "person"}},
    }
    live = {
        "version": 3,
        "currency": "INR",
        "sensitive_topics": [],
        "topics": {"Shipping": {"mode": "draft", "min_confidence": 0.7}},
    }
    put_policy(owner_engine, person.tenant_id, 2, old, active=False)
    put_policy(owner_engine, person.tenant_id, 3, live, active=True)
    body = client.get(URL).json()
    assert body["version"] == 3
    assert [t["topic"] for t in body["topics"]] == ["Shipping"]
    assert body["topics"][0]["min_confidence"] == 0.7
    assert "OldRule" not in json.dumps(body) and "Refunds" not in json.dumps(body)


# ---- 4: money is a string -----------------------------------------------------------------


def test_max_amount_is_a_json_string_never_a_float(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    doc = {
        "version": 4,
        "currency": "INR",
        "sensitive_topics": [],
        "topics": {"Refunds": {"mode": "draft", "min_confidence": 0.9, "max_amount": "25000.50"}},
    }
    put_policy(owner_engine, person.tenant_id, 4, doc, active=True)
    amount = client.get(URL).json()["topics"][0]["max_amount"]["amount"]
    assert isinstance(amount, str) and amount == "25000.50"
    default_amount = desk("admin")[1].get(URL).json()
    assert isinstance(by_topic(default_amount)["Refunds"]["max_amount"]["amount"], str)


# ---- 5: sensitive topics ------------------------------------------------------------------


def test_a_sensitive_topic_is_shown_as_a_person_rule_without_an_amount(desk: Make) -> None:
    _, client = desk("admin")
    topics = client.get(URL).json()["topics"]
    complaints = [t for t in topics if t["topic"] == "Complaints"]
    assert len(complaints) == 1
    assert complaints[0]["mode"] == "person"
    assert complaints[0]["min_confidence"] == 1.0
    assert complaints[0]["max_amount"] is None
    # file order first, then the sensitive topics
    assert [t["topic"] for t in topics] == ["Refunds", "Orders", "Complaints"]


def test_a_sensitive_topic_already_in_topics_is_not_duplicated(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    doc = {
        "version": 1,
        "currency": "INR",
        "sensitive_topics": ["Complaints", "Legal"],
        "topics": {"Complaints": {"mode": "person", "min_confidence": 0.5}},
    }
    put_policy(owner_engine, person.tenant_id, 1, doc, active=True)
    topics = client.get(URL).json()["topics"]
    assert [t["topic"] for t in topics] == ["Complaints", "Legal"]
    assert topics[0]["min_confidence"] == 0.5  # the explicit rule wins
    assert topics[1]["mode"] == "person" and topics[1]["min_confidence"] == 1.0


def test_a_missing_min_confidence_is_shown_as_the_strictest_1_0(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    doc = {
        "version": 1,
        "currency": "INR",
        "sensitive_topics": [],
        "topics": {"Shipping": {"mode": "draft"}},
    }
    put_policy(owner_engine, person.tenant_id, 1, doc, active=True)
    assert client.get(URL).json()["topics"][0]["min_confidence"] == 1.0


# ---- 6: roles -----------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "supervisor", "agent", "reviewer", "ml_lead"])
def test_every_signed_in_role_may_read_the_policy(desk: Make, role: str) -> None:
    _, client = desk(role)
    assert client.get(URL).status_code == 200


def test_no_session_is_401() -> None:
    assert TestClient(app).get(URL).status_code == 401


# ---- 7, 8: no auto_send, no personal data -------------------------------------------------


def test_auto_send_is_never_returned(desk: Make) -> None:
    _, client = desk("admin")
    response = client.get(URL)
    assert "auto_send" not in response.text
    assert set(response.json()) == {"version", "topics", "pending"}
    for rule in response.json()["topics"]:
        assert rule["mode"] in {"draft", "person"}


def test_no_log_line_carries_the_signed_in_email(
    desk: Make, caplog: pytest.LogCaptureFixture
) -> None:
    person, client = desk("admin")
    with caplog.at_level(logging.DEBUG):
        assert client.get(URL).status_code == 200
    assert person.email not in caplog.text
