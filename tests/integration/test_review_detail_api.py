# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 5 (.claude/reports/plan-pr5-review-detail.md): `GET /api/v1/review-items/{id}` is real.

Spec: docs/03-api-contract.md (detail shape), docs/01-product-spec.md S4, ADR-0026, ADR-0028..0032.
Defaults taken (decisions-log; a later change shows up as a failing test):
- Any signed-in role of the tenant may read the detail (same as the Inbox draft).
- `message.from_email` is the raw sender address (the UI masks it).
  Flagged: privacy, Ajit to confirm.
- Every review status (pending, approved, rejected, expired) is readable; a link must not 404.
- `confidence` is null (never 0) when the message has no classification.
- Slots are filled live from the customer's record; when the customer system is down, a reference
  cannot be filled or G6b fails now, `draft.unavailable` is true, `draft.body` is null, every fact
  value is null and `checks` is empty. Still HTTP 200.
- `documents` passes through only entries whose `doc`, `version` and `section` are strings.
- The endpoint is read only: no audit row, job, outbox row or change to the item.
Bad uuid, unknown id, other tenant's id, message not `ready`: 404 `not_found`.
"""

import json
import logging
from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.deps import get_store
from apps.api.main import app
from tests.integration.compose_helpers import (
    REFUND_ID,
    SENTINEL_AMOUNT,
    SENTINEL_EMAIL,
    SENTINEL_NAME,
    World,
    add_mail,
    drafts,
    make_world,  # noqa: F401  (fixture)
    review_items,
    sentinel_system,
    world,  # noqa: F401  (fixture)
)
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.customer_panel_helpers import (
    API,
    Wiring,
    wiring,  # noqa: F401  (fixture)
)
from tests.integration.draft_helpers import client_for, composed
from tests.integration.review_helpers import add_review_item
from zyrox.common.storage import ObjectStore
from zyrox.guardrails.grounding import GroundingResult

BODY_MARK = "BODYTEXT-ZQX-invented-mail-body"
SUBJECT_MARK = "SUBJECT-ZQX-invented"
FORBIDDEN = [SENTINEL_NAME, "Zorblat", "Quimby", "4,321", SENTINEL_AMOUNT, "98765 41001"]
KEYS = {
    "id",
    "customer_name",
    "channel",
    "subject",
    "reason_code",
    "reason_text",
    "age_s",
    "version",
    "confidence",
    "trace_id",
    "message",
    "draft",
    "facts",
    "documents",
    "checks",
}


@pytest.fixture(autouse=True)
def api_uses_the_test_bucket(store: ObjectStore) -> Iterator[None]:
    app.dependency_overrides[get_store] = lambda: store
    yield
    app.dependency_overrides.pop(get_store, None)


def url(review: UUID | str) -> str:
    return f"{API}/review-items/{review}"


def review_of(owner: Engine, world: World, message: UUID) -> UUID:
    (row,) = [r for r in review_items(owner, world.tenant) if r.inbound_message_id == message]
    return row.id  # type: ignore[no-any-return]  # Row attributes are untyped Any


def give_text(owner: Engine, store: ObjectStore, message: UUID, body: str, subject: str) -> None:
    key = f"text/{uuid4().hex}"
    store.put(key, json.dumps({"reply": body}).encode(), "application/json")
    with owner.begin() as c:
        c.execute(
            text("update inbound_messages set text_ref = :k, subject = :s where id = :m"),
            {"k": key, "s": subject, "m": message},
        )


def get(client: TestClient, review: UUID | str) -> dict[str, Any]:
    response = client.get(url(review))
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    return out


def count(owner: Engine, table: str, tenant: object) -> int:
    with owner.connect() as c:
        return int(
            c.execute(
                text(f"select count(*) from {table} where tenant_id = :t"),  # noqa: S608  (table names come from information_schema or test constants, no user input)
                {"t": tenant},
            ).scalar_one()
        )


def refund_item(
    app_engine: Engine, owner: Engine, world: World, wiring: Wiring, **mail: Any
) -> tuple[UUID, UUID]:
    """A composed refund draft: (message, review item). The fake record is `sentinel_system()`."""
    system = mail.pop("system", None) or sentinel_system()
    message = composed(app_engine, owner, world, wiring, system, **mail)
    return message, review_of(owner, world, message)


# ---- 3. a pending item with a draft -----------------------------------------------------------


def test_a_pending_item_returns_the_message_and_the_draft_filled_from_the_live_record(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring, store: ObjectStore
) -> None:
    message, review = refund_item(app_engine, owner_engine, world, wiring)
    give_text(owner_engine, store, message, BODY_MARK, SUBJECT_MARK)
    out = get(client_for(world), review)
    assert set(out) == KEYS
    assert out["id"] == str(review)
    assert out["channel"] == "email"
    assert out["subject"] == SUBJECT_MARK
    assert out["message"] == {"from_email": SENTINEL_EMAIL, "body_text": BODY_MARK}
    assert out["draft"]["state"] == "draft"
    assert out["draft"]["unavailable"] is False
    body = out["draft"]["body"]
    assert SENTINEL_NAME in body and REFUND_ID in body and "4,321.09" in body
    assert "{{" not in body
    assert out["trace_id"].startswith("trace-")
    assert out["reason_code"] == "within_policy"


def test_facts_have_live_values_and_a_source_label(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    facts = {f["label"]: f for f in get(client_for(world), review)["facts"]}
    assert facts["Refund amount"]["value"] == "₹4,321.09"
    assert facts["Refund amount"]["source"] == f"refunds {REFUND_ID} · amount"
    assert facts["Customer name"]["value"] == SENTINEL_NAME
    assert set(facts["Refund number"]) == {"label", "value", "source"}


def test_the_checks_are_the_stored_gates_plus_grounding_checked_again_now(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    checks = get(client_for(world), review)["checks"]
    assert {c["gate"] for c in checks} >= {"G6a", "G7", "G6b"}
    g6b = [c for c in checks if c["gate"] == "G6b"]
    assert g6b == [{"gate": "G6b", "name": "grounding (checked again now)", "passed": True}]
    assert all(set(c) == {"gate", "name", "passed"} for c in checks)


def test_confidence_comes_from_the_classification(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring, confidence=0.93)
    assert get(client_for(world), review)["confidence"] == pytest.approx(0.93)


def test_a_message_with_no_classification_has_null_confidence_never_zero(
    owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = add_mail(owner_engine, world, classify=False)
    review = add_review_item(owner_engine, world.tenant, message)
    out = get(client_for(world), review)
    assert out["confidence"] is None


def test_documents_default_to_an_empty_list(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    assert get(client_for(world), review)["documents"] == []


def test_documents_pass_through_only_well_formed_entries(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    good = {"doc": "Refund policy", "version": "v4", "section": "2.1"}
    stored = [
        good,
        {"doc": "No version", "section": "1"},
        {"doc": "Number version", "version": 4, "section": "1"},
        {"doc": None, "version": "v1", "section": "1"},
        {"doc": "No section", "version": "v1"},
        "just a string",
    ]
    with owner_engine.begin() as c:
        c.execute(
            text(
                "update draft_replies set documents = cast(:d as jsonb) where review_item_id = :r"
            ),
            {"d": json.dumps(stored), "r": review},
        )
    assert get(client_for(world), review)["documents"] == [good]


# ---- 4. customer values are never stored ------------------------------------------------------


def test_no_customer_value_is_stored_anywhere_after_a_view(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    out = get(client_for(world), review)
    assert SENTINEL_NAME in out["draft"]["body"]  # the value was filled live
    (draft,) = drafts(owner_engine, world.tenant)
    assert "{{customer_name}}" in draft.body_template
    stored = json.dumps([str(v) for v in tuple(draft)])
    for value in ("Zorblat", "Quimby", "4,321", SENTINEL_AMOUNT):
        assert value not in stored
    with owner_engine.connect() as c:
        tables = [
            r[0]
            for r in c.execute(
                text(
                    "select table_name from information_schema.columns"
                    " where table_schema = 'public' and column_name = 'tenant_id'"
                )
            )
        ]
        for table in tables:
            for value in ("Zorblat", "Quimby", "4,321", SENTINEL_AMOUNT):
                found = c.execute(
                    text(
                        f'select count(*) from "{table}" x where x.tenant_id = :t'  # noqa: S608  (table names come from information_schema or test constants, no user input)
                        " and cast(to_jsonb(x) as text) like :p"
                    ),
                    {"t": world.tenant, "p": f"%{value}%"},
                ).scalar_one()
                assert found == 0, (table, value)


# ---- 5 and 6. unavailable ---------------------------------------------------------------------


def assert_unavailable(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    assert out["draft"]["unavailable"] is True
    assert out["draft"]["body"] is None
    assert all(f["value"] is None for f in out["facts"])
    for value in FORBIDDEN:
        assert value not in response.text
    return out


def test_a_customer_system_that_is_down_gives_200_and_an_unavailable_draft(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    system = sentinel_system()
    _, review = refund_item(app_engine, owner_engine, world, wiring, system=system)
    system.error = psycopg.OperationalError("connection refused")
    out = assert_unavailable(client_for(world).get(url(review)))
    assert out["checks"] == []
    assert out["draft"]["state"] == "draft"
    assert out["reason_code"] == "within_policy"
    assert out["facts"] != []  # labels and sources stay, values do not


def test_a_secret_that_cannot_be_read_is_unavailable_not_a_500(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    wiring.open_error = OSError("secret file not found")
    assert_unavailable(client_for(world).get(url(review)))


def test_a_record_that_changed_so_a_reference_cannot_be_filled_is_unavailable(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    system = sentinel_system()
    _, review = refund_item(app_engine, owner_engine, world, wiring, system=system)
    system.refunds.clear()
    out = assert_unavailable(client_for(world).get(url(review)))
    assert out["checks"] == []


def test_a_grounding_failure_now_is_unavailable_and_shows_g6b_failed(
    app_engine: Engine,
    owner_engine: Engine,
    world: World,
    wiring: Wiring,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    monkeypatch.setattr(
        "zyrox.compose.view.grounding_check",
        lambda *_a, **_k: GroundingResult(passed=False, unknown=[]),
    )
    out = assert_unavailable(client_for(world).get(url(review)))
    g6b = [c for c in out["checks"] if c["gate"] == "G6b"]
    assert len(g6b) == 1 and g6b[0]["passed"] is False


# ---- 7. person mode ---------------------------------------------------------------------------


def test_a_person_item_has_state_person_no_body_no_facts_and_a_reason(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(
        app_engine, owner_engine, world, wiring, system=sentinel_system(in_days=-3)
    )
    response = client_for(world).get(url(review))
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["draft"] == {"body": None, "state": "person", "unavailable": False}
    assert out["facts"] == [] and out["checks"] == []
    assert out["reason_code"] == "refund_overdue"
    assert out["reason_text"] == "The refund date has passed, so a person checks it."
    for value in FORBIDDEN:
        assert value not in response.text
    assert wiring.opened == []  # the customer system is not asked for a person item


def test_a_review_item_with_no_draft_row_is_person_mode(
    owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = add_mail(owner_engine, world)
    review = add_review_item(owner_engine, world.tenant, message)
    out = get(client_for(world), review)
    assert out["draft"]["state"] == "person" and out["draft"]["body"] is None
    assert out["facts"] == [] and out["checks"] == []
    assert wiring.opened == []


# ---- 8. same as the list ----------------------------------------------------------------------


def test_the_shared_fields_equal_what_the_list_returns(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring, store: ObjectStore
) -> None:
    message, review = refund_item(app_engine, owner_engine, world, wiring)
    give_text(owner_engine, store, message, BODY_MARK, SUBJECT_MARK)
    with owner_engine.begin() as c:
        c.execute(
            text("update inbound_messages set from_name = 'Asha Invented' where id = :m"),
            {"m": message},
        )
    client = client_for(world)
    (listed,) = client.get(f"{API}/review-items", params={"status": "pending"}).json()["items"]
    out = get(client, review)
    for key in (
        "id",
        "customer_name",
        "channel",
        "subject",
        "reason_code",
        "reason_text",
        "version",
    ):
        assert out[key] == listed[key], key
    assert out["customer_name"] == "Asha Invented"
    assert abs(out["age_s"] - listed["age_s"]) <= 2


def test_without_a_name_the_customer_is_the_address_like_the_list(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    assert get(client_for(world), review)["customer_name"] == SENTINEL_EMAIL


# ---- 9. any status is readable, reading writes nothing -----------------------------------------


@pytest.mark.parametrize("status", ["approved", "rejected", "expired"])
def test_a_handled_item_is_still_readable(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring, status: str
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    with owner_engine.begin() as c:
        c.execute(
            text("update review_items set status = :s where id = :i"), {"s": status, "i": review}
        )
    out = get(client_for(world), review)
    assert out["id"] == str(review)
    assert out["draft"]["state"] == "draft"


def test_reading_writes_nothing(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    client = client_for(world)  # sign-in writes its own audit rows; count after it
    tables = ("audit_events", "jobs", "review_items", "draft_replies", "effect_outbox")
    with owner_engine.connect() as c:
        have = {
            t: c.execute(text("select to_regclass(:n)"), {"n": f"public.{t}"}).scalar() is not None
            for t in tables
        }
    before = {t: count(owner_engine, t, world.tenant) for t in tables if have[t]}
    row_before = tuple(review_items(owner_engine, world.tenant)[0])
    get(client, review)
    get(client, review)
    assert {t: count(owner_engine, t, world.tenant) for t in before} == before
    assert tuple(review_items(owner_engine, world.tenant)[0]) == row_before


# ---- 10. ids, sign-in, roles ------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["not-a-uuid", "12345", "00000000-0000-0000-0000-00000000000"])
def test_a_bad_id_is_404_not_found(world: World, wiring: Wiring, bad: str) -> None:
    response = client_for(world).get(url(bad))
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_an_unknown_id_is_404_not_found(world: World, wiring: Wiring) -> None:
    response = client_for(world).get(url(uuid4()))
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_an_item_whose_message_is_not_ready_is_404(
    owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = add_mail(owner_engine, world)
    review = add_review_item(owner_engine, world.tenant, message)
    with owner_engine.begin() as c:
        c.execute(text("update inbound_messages set state = 'new' where id = :m"), {"m": message})
    response = client_for(world).get(url(review))
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_no_session_is_401(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    assert TestClient(app).get(url(review)).status_code == 401


@pytest.mark.parametrize("role", ["agent", "reviewer", "supervisor", "admin"])
def test_every_signed_in_role_of_the_tenant_gets_the_detail(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring, role: str
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    out = get(client_for(world, owner_engine, role), review)
    assert SENTINEL_NAME in out["draft"]["body"]


# ---- 11. logs ---------------------------------------------------------------------------------


def test_nothing_from_the_mail_or_the_record_reaches_the_logs(
    app_engine: Engine,
    owner_engine: Engine,
    world: World,
    wiring: Wiring,
    store: ObjectStore,
    caplog: pytest.LogCaptureFixture,
) -> None:
    system = sentinel_system()
    message, review = refund_item(app_engine, owner_engine, world, wiring, system=system)
    give_text(owner_engine, store, message, BODY_MARK, SUBJECT_MARK)
    client = client_for(world)
    with caplog.at_level(logging.DEBUG):
        assert get(client, review)["draft"]["unavailable"] is False
        system.error = psycopg.OperationalError(f"refused for {SENTINEL_EMAIL} {SENTINEL_NAME}")
        wiring.clock.advance(301)
        assert get(client, review)["draft"]["unavailable"] is True
    for value in (*FORBIDDEN, BODY_MARK, SUBJECT_MARK, SENTINEL_EMAIL, "mail-7.example"):
        assert value not in caplog.text
    assert f"draft_view_unavailable id={message}" in caplog.text


# ---- 12. decisions stay stubs -----------------------------------------------------------------


def test_approve_reject_and_assign_still_return_501_and_change_nothing(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    client = client_for(world)
    headers = {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}
    for action, body in (
        ("approve", {"version": 1}),
        ("reject", {"version": 1, "reason": "x"}),
        ("assign", {"version": 1}),
    ):
        assert client.post(f"{url(review)}/{action}", json=body, headers=headers).status_code == 501
    with owner_engine.connect() as c:
        row = c.execute(
            text("select status, version from review_items where id = :i"), {"i": review}
        ).one()
    assert tuple(row) == ("pending", 1)


def test_there_is_no_write_method_on_the_detail(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    _, review = refund_item(app_engine, owner_engine, world, wiring)
    client = client_for(world)
    for method in ("put", "patch", "delete"):
        assert getattr(client, method)(url(review)).status_code in (403, 404, 405)
