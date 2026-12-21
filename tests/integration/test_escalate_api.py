# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 4 (.claude/reports/plan-pr4-escalate-aiops.md): `POST /messages/{id}/escalate` is real.

Spec: docs/03-api-contract.md (Inbox row, admin and agent), docs/04-data-model.md (review_items),
ADR-0026. Defaults taken (decisions-log 2026-12-21; a later change shows up as a failing test):
- admin and agent may escalate; supervisor and reviewer get 403. No session is 401, a missing CSRF
  header is 403 `csrf`.
- Success is 204. It creates one `review_items` row (reason_code `sent_by_person`, status pending,
  the message's trace_id, reason_text `Sent by a person: <masked reason>`) and one audit row
  `message.escalated` (actor user, subject message, detail holds the review item id only).
- If an item already exists for the message (AI-queued or an earlier escalate) the answer is 204,
  the item is untouched, nothing is audited and the new reason is dropped.
- The reason is 1..500 characters after trimming, else 422 `reason_required`. It is masked
  (email address, phone number) before storage; the raw text is in no table and no log.
- Unknown, malformed or other-tenant message id is 404 `not_found`; nothing is written.
- The item and the audit row commit together.
"""

import contextlib
import logging
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.customer_helpers import purge
from tests.integration.fast_helpers import add_account, add_message
from tests.integration.helpers import API, Person, csrf, sign_in_fully
from tests.integration.review_helpers import add_review_item

Make = Callable[..., tuple[Person, TestClient, UUID]]
RAW_EMAIL = "zqx.raw@private-leak.example"
RAW_PHONE = "9876543210"


@pytest.fixture
def desk(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Make]:
    tenants: list[UUID] = []

    def make(role: str = "agent") -> tuple[Person, TestClient, UUID]:
        person = make_person(role=role)
        tenants.append(person.tenant_id)
        client = TestClient(app)
        sign_in_fully(client, person)
        message = add_message(
            owner_engine, person.tenant_id, add_account(owner_engine, person.tenant_id)
        )
        return person, client, message

    try:
        yield make
    finally:
        with owner_engine.begin() as c:
            for t in tenants:
                for table in ("review_items", "audit_events"):
                    try:
                        with c.begin_nested():
                            c.execute(
                                text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                                {"t": t},
                            )
                    except Exception:  # noqa: S110  (append-only table may refuse the delete)
                        pass
        purge(owner_engine, tenants)


def escalate(client: TestClient, message: object, reason: object = "Needs a person") -> Any:
    return client.post(
        f"{API}/messages/{message}/escalate", json={"reason": reason}, headers=csrf(client)
    )


def items(owner: Engine, tenant: UUID) -> list[Any]:
    with owner.connect() as c:
        return list(
            c.execute(
                text(
                    "select id, inbound_message_id, reason_code, reason_text, status, trace_id"
                    " from review_items where tenant_id = :t order by created_at"
                ),
                {"t": tenant},
            )
        )


def audits(owner: Engine, tenant: UUID) -> list[Any]:
    with owner.connect() as c:
        return list(
            c.execute(
                text(
                    "select actor_kind, actor_user_id, action, result, subject_type, subject_id,"
                    " trace_id, detail from audit_events"
                    " where tenant_id = :t and action = 'message.escalated' order by id"
                ),
                {"t": tenant},
            )
        )


def message_trace(owner: Engine, message: UUID) -> str:
    with owner.connect() as c:
        return c.execute(  # type: ignore[no-any-return]
            text("select trace_id from inbound_messages where id = :m"), {"m": message}
        ).scalar_one()


# ---- happy path -----------------------------------------------------------------------


def test_an_agent_escalates_a_ready_message_and_it_lands_in_needs_approval(
    desk: Make, owner_engine: Engine
) -> None:
    person, client, message = desk("agent")
    response = escalate(client, message, "Customer is upset")
    assert response.status_code == 204, response.text
    (item,) = items(owner_engine, person.tenant_id)
    assert item.inbound_message_id == message
    assert item.reason_code == "sent_by_person"
    assert item.status == "pending"
    assert item.trace_id == message_trace(owner_engine, message)
    assert "Customer is upset" in item.reason_text
    listed = client.get(f"{API}/review-items", params={"status": "pending"}).json()["items"]
    assert [str(i["id"]) for i in listed] == [str(item.id)]
    assert client.get(f"{API}/review-items/count").json() == {"pending": 1}


def test_an_admin_may_escalate_too(desk: Make, owner_engine: Engine) -> None:
    person, client, message = desk("admin")
    assert escalate(client, message).status_code == 204
    assert len(items(owner_engine, person.tenant_id)) == 1


def test_escalating_writes_one_audit_row_with_no_reason_text(
    desk: Make, owner_engine: Engine
) -> None:
    person, client, message = desk("agent")
    assert escalate(client, message, "Please look, urgent").status_code == 204
    (row,) = audits(owner_engine, person.tenant_id)
    (item,) = items(owner_engine, person.tenant_id)
    assert row.actor_kind == "user" and row.result == "ok"
    assert row.subject_type == "message" and str(row.subject_id) == str(message)
    assert row.trace_id == message_trace(owner_engine, message)
    assert row.actor_user_id is not None
    assert str(row.detail.get("review_item_id")) == str(item.id)
    assert "urgent" not in str(row.detail)


# ---- idempotence ----------------------------------------------------------------------


def test_escalating_twice_gives_one_item_and_one_audit_row(
    desk: Make, owner_engine: Engine
) -> None:
    person, client, message = desk("agent")
    assert escalate(client, message, "First reason").status_code == 204
    assert escalate(client, message, "Second reason").status_code == 204
    (item,) = items(owner_engine, person.tenant_id)
    assert "First reason" in item.reason_text and "Second reason" not in item.reason_text
    assert len(audits(owner_engine, person.tenant_id)) == 1


def test_escalating_a_message_the_ai_already_queued_changes_and_audits_nothing(
    desk: Make, owner_engine: Engine
) -> None:
    person, client, message = desk("agent")
    existing = add_review_item(
        owner_engine,
        person.tenant_id,
        message,
        reason_code="refund_overdue",
        reason_text="The AI queued this.",
    )
    assert escalate(client, message, "Sent by me").status_code == 204
    (item,) = items(owner_engine, person.tenant_id)
    assert item.id == existing
    assert item.reason_code == "refund_overdue"
    assert item.reason_text == "The AI queued this."
    assert audits(owner_engine, person.tenant_id) == []


# ---- privacy --------------------------------------------------------------------------


def test_the_reason_is_stored_masked_and_the_raw_values_are_nowhere(
    desk: Make, owner_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    person, client, message = desk("agent")
    with caplog.at_level(logging.DEBUG):
        response = escalate(client, message, f"Call {RAW_PHONE} or write {RAW_EMAIL} please")
    assert response.status_code == 204
    (item,) = items(owner_engine, person.tenant_id)
    assert RAW_EMAIL not in item.reason_text and RAW_PHONE not in item.reason_text
    assert "***" in item.reason_text
    (row,) = audits(owner_engine, person.tenant_id)
    assert RAW_EMAIL not in str(row.detail) and RAW_PHONE not in str(row.detail)
    assert RAW_EMAIL not in caplog.text and RAW_PHONE not in caplog.text
    assert RAW_EMAIL not in response.text and RAW_PHONE not in response.text


# ---- bad reason -----------------------------------------------------------------------


@pytest.mark.parametrize("reason", ["", "   ", "x" * 501])
def test_an_empty_blank_or_too_long_reason_is_422_and_writes_nothing(
    desk: Make, owner_engine: Engine, reason: str
) -> None:
    person, client, message = desk("agent")
    response = escalate(client, message, reason)
    assert response.status_code == 422, response.text
    assert items(owner_engine, person.tenant_id) == []
    assert audits(owner_engine, person.tenant_id) == []


def test_a_reason_of_exactly_500_characters_is_accepted(desk: Make, owner_engine: Engine) -> None:
    person, client, message = desk("agent")
    assert escalate(client, message, "x" * 500).status_code == 204
    assert len(items(owner_engine, person.tenant_id)) == 1


def test_a_bad_reason_that_is_not_blank_is_named_reason_required(desk: Make) -> None:
    _, client, message = desk("agent")
    response = escalate(client, message, "   ")
    assert response.status_code == 422
    assert "reason_required" in response.text


# ---- wrong message --------------------------------------------------------------------


def test_an_unknown_or_malformed_message_id_is_404(desk: Make, owner_engine: Engine) -> None:
    person, client, _ = desk("agent")
    for bad in (uuid4(), "not-a-uuid"):
        response = escalate(client, bad)
        assert response.status_code == 404, response.text
        assert response.json()["code"] == "not_found"
    assert items(owner_engine, person.tenant_id) == []


def test_a_message_of_another_tenant_is_404_and_untouched(desk: Make, owner_engine: Engine) -> None:
    person_a, client_a, _ = desk("agent")
    person_b, _, message_b = desk("agent")
    response = escalate(client_a, message_b)
    assert response.status_code == 404 and response.json()["code"] == "not_found"
    assert items(owner_engine, person_b.tenant_id) == []
    assert items(owner_engine, person_a.tenant_id) == []
    assert audits(owner_engine, person_b.tenant_id) == []


def test_a_message_that_is_not_ready_is_404(desk: Make, owner_engine: Engine) -> None:
    person, client, message = desk("agent")
    with owner_engine.begin() as c:
        c.execute(text("update inbound_messages set state = 'new' where id = :m"), {"m": message})
    assert escalate(client, message).status_code == 404
    assert items(owner_engine, person.tenant_id) == []


# ---- who may ----------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["supervisor", "reviewer"])
def test_supervisor_and_reviewer_get_403_and_nothing_is_written(
    desk: Make, owner_engine: Engine, role: str
) -> None:
    person, client, message = desk(role)
    response = escalate(client, message)
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "forbidden"
    assert items(owner_engine, person.tenant_id) == []
    assert audits(owner_engine, person.tenant_id) == []


def test_no_session_is_401() -> None:
    response = TestClient(app).post(f"{API}/messages/{uuid4()}/escalate", json={"reason": "x"})
    assert response.status_code == 401


def test_a_missing_csrf_header_is_403_csrf(desk: Make, owner_engine: Engine) -> None:
    person, client, message = desk("agent")
    response = client.post(f"{API}/messages/{message}/escalate", json={"reason": "Needs a person"})
    assert response.status_code == 403
    assert response.json()["code"] == "csrf"
    assert items(owner_engine, person.tenant_id) == []


# ---- one transaction --------------------------------------------------------------------


def test_the_item_and_the_audit_row_commit_together(desk: Make, owner_engine: Engine) -> None:
    person, client, message = desk("agent")
    name = f"fail_{uuid4().hex[:8]}"
    with owner_engine.begin() as c:
        c.execute(
            text(
                f"create function {name}() returns trigger language plpgsql as $$ begin"
                f" if new.tenant_id = '{person.tenant_id}' and new.action = 'message.escalated'"
                " then raise exception 'forced failure'; end if; return new; end $$"
            )
        )
        c.execute(
            text(
                f"create trigger {name} before insert on audit_events"
                f" for each row execute function {name}()"
            )
        )
    try:
        status = 500
        with contextlib.suppress(Exception):  # the test client re-raises the server error
            status = escalate(client, message).status_code
        assert status >= 500 and status != 501  # a real failure, not the unbuilt stub
        assert items(owner_engine, person.tenant_id) == []
    finally:
        with owner_engine.begin() as c:
            c.execute(text(f"drop trigger if exists {name} on audit_events"))
            c.execute(text(f"drop function if exists {name}()"))
