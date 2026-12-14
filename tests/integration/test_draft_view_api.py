# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""M5.2d: `GET /api/v1/messages/{id}/draft` (ADR-0026 decisions 2, 5 and 7; plan acceptance 1-13).

Interface assumed (from `.claude/reports/m5-2d-plan.md`; the coder must match, or tell QA):
- 200 with `state` "draft" | "person" | "none", `draft_only` always true, `review_status`, `mode`,
  `reason_code`, `reason_text`, `confidence`, `intent`, `topic`, `policy_version`, `template_id`,
  `template_version`, `unavailable`, `body`, `facts[{label, value, source}]`,
  `checks[{gate, name, passed}]`, `trace_id`. No `sent` field anywhere.
- 404 `not_found` for a bad uuid or a message of another tenant; 401 without a session.
- The record is read live through `get_customer_opener` and `get_customer_cache` (5 minutes).
- `unavailable: true` means no body and every fact value null, still HTTP 200.
- The G6b entry in `checks` is named "grounding (checked again now)"; the view calls
  `grounding_check` from its own module namespace (`zyrox.compose.view.grounding_check`).
The endpoint is read-only: no outbox row, no job, no change to the review item.
"""

import json
import logging
import re
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.compose_helpers import (
    ORDER_A,
    REFUND_ID,
    SENTINEL_AMOUNT,
    SENTINEL_EMAIL,
    SENTINEL_NAME,
    World,
    add_mail,
    drafts,
    make_world,  # noqa: F401  (fixture)
    outbox_count,
    review_items,
    run_compose,
    sentinel_system,
    world,  # noqa: F401  (fixture)
)
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.customer_panel_helpers import (
    API,
    Wiring,
    wiring,  # noqa: F401  (fixture)
)
from tests.integration.draft_helpers import client_for, composed, draft_url, get_draft
from zyrox.guardrails.grounding import GroundingResult

FORBIDDEN = [
    "Zorblat",
    "Quimby",
    SENTINEL_AMOUNT,
    "4,321",
    SENTINEL_EMAIL,
    "mail-7.example",
    "98765 41001",
]


def count(owner: Engine, table: str, tenant: object) -> int:
    with owner.connect() as c:
        return int(
            c.execute(
                text(f"select count(*) from {table} where tenant_id = :t"),  # noqa: S608
                {"t": tenant},
            ).scalar_one()
        )


# ---- 1. a draft --------------------------------------------------------------------------------


def test_a_refund_draft_returns_the_body_with_the_live_name_refund_id_and_amount(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    out = get_draft(client_for(world), message)
    assert out["state"] == "draft"
    assert out["draft_only"] is True
    assert out["unavailable"] is False
    assert out["review_status"] == "pending"
    assert out["mode"] == "draft"
    assert SENTINEL_NAME in out["body"]
    assert REFUND_ID in out["body"]
    assert "4,321.09" in out["body"]
    assert "{{" not in out["body"]


def test_a_draft_says_why_how_sure_and_which_template_and_policy(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system(), confidence=0.93)
    out = get_draft(client_for(world), message)
    assert out["reason_code"] == "within_policy"
    assert out["reason_text"] == (
        "Within the rules, so a draft was written from the customer's record."
    )
    assert out["confidence"] == pytest.approx(0.93)
    assert out["intent"] == "REFUND_STATUS"
    assert out["topic"] == "Refunds"
    assert (out["template_id"], out["template_version"], out["policy_version"]) == (
        "refund_approved",
        1,
        1,
    )
    assert out["trace_id"].startswith("trace-")


def test_the_response_never_says_a_mail_was_sent(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    out = get_draft(client_for(world), message)
    assert "sent" not in out
    assert out["draft_only"] is True


# ---- 2. delivery -------------------------------------------------------------------------------


def test_a_delivery_draft_states_the_status_word_and_never_a_date(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(
        app_engine,
        owner_engine,
        world,
        wiring,
        sentinel_system(),
        topic="Orders",
        intent="ORDER_STATUS",
    )
    out = get_draft(client_for(world), message)
    assert out["state"] == "draft"
    assert out["template_id"] == "delivery_status"
    assert "is shipped." in out["body"]
    assert ORDER_A in out["body"]
    rest = out["body"].replace(ORDER_A, "")
    assert not re.search(r"\d{4}-\d{2}-\d{2}", rest)
    assert not re.search(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b", rest)


# ---- 3. a person -------------------------------------------------------------------------------


def test_a_person_item_returns_the_reason_and_no_body_and_no_facts(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system(in_days=-3))
    out = get_draft(client_for(world), message)
    assert out["state"] == "person"
    assert out["mode"] == "person"
    assert out["reason_code"] == "refund_overdue"
    assert out["reason_text"] == "The refund date has passed, so a person checks it."
    assert out["body"] is None
    assert out["facts"] == []
    assert out["checks"] == []
    assert out["draft_only"] is True
    assert out["review_status"] == "pending"
    assert out["unavailable"] is False


def test_a_person_item_carries_nothing_from_the_customer_record(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system(in_days=-3))
    response = client_for(world).get(draft_url(message))
    for value in FORBIDDEN:
        assert value not in response.text


def test_a_person_item_does_not_ask_the_customer_system(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system(in_days=-3))
    get_draft(client_for(world), message)
    assert wiring.opened == []


# ---- 4. none -----------------------------------------------------------------------------------


def test_a_message_with_no_review_item_returns_state_none(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = add_mail(owner_engine, world)  # classified, but the compose job has not run
    out = get_draft(client_for(world), message)
    assert out["state"] == "none"
    assert out["reason_text"] == "No draft was written for this message."
    assert out["draft_only"] is True
    assert out["body"] is None
    assert out["facts"] == []
    assert out["checks"] == []
    assert out["review_status"] is None
    assert out["mode"] is None
    assert wiring.opened == []


def test_a_mail_of_another_kind_returns_state_none(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = add_mail(owner_engine, world, topic="Other", intent="GENERAL_QUERY")
    run_compose(app_engine, owner_engine, world, message, sentinel_system())
    assert get_draft(client_for(world), message)["state"] == "none"


# ---- 5. facts are live, never read from our tables ---------------------------------------------


def test_facts_carry_live_values_and_a_source_reference(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    out = get_draft(client_for(world), message)
    facts = {f["label"]: f for f in out["facts"]}
    assert facts["Refund amount"]["value"] == "₹4,321.09"
    assert facts["Refund amount"]["source"] == f"refunds {REFUND_ID} · amount"
    assert facts["Refund number"]["value"] == REFUND_ID
    assert facts["Customer name"]["value"] == SENTINEL_NAME
    assert facts["Customer name"]["source"].startswith("customers ")
    assert facts["Customer name"]["source"].endswith(" · name")


def test_a_changed_record_shows_the_new_value_once_the_cache_has_expired(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    system = sentinel_system()
    message = composed(app_engine, owner_engine, world, wiring, system)
    client = client_for(world)
    assert "4,321.09" in get_draft(client, message)["body"]
    system.refunds[0] = system.refunds[0].model_copy(update={"amount": Decimal("99.50")})
    wiring.clock.advance(301)
    out = get_draft(client, message)
    assert "99.50" in out["body"]
    assert "4,321" not in out["body"]


def test_the_stored_wording_holds_slot_tokens_and_no_name_or_amount(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    composed(app_engine, owner_engine, world, wiring, sentinel_system())
    (draft,) = drafts(owner_engine, world.tenant)
    assert "{{customer_name}}" in draft.body_template
    assert "{{refund_amount}}" in draft.body_template
    stored = json.dumps([str(v) for v in tuple(draft)])
    for value in FORBIDDEN:
        assert value not in stored
    assert not re.search(r"\d", draft.body_template.replace("{{", "").replace("}}", ""))
    assert not re.search(r"[₹$€£]", draft.body_template)


# ---- 6. grounding is checked again now ---------------------------------------------------------


def test_the_grounding_check_runs_again_and_is_shown_as_checked_now(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    out = get_draft(client_for(world), message)
    g6b = [c for c in out["checks"] if c["gate"] == "G6b"]
    assert g6b == [{"gate": "G6b", "name": "grounding (checked again now)", "passed": True}]
    assert all(c["passed"] for c in out["checks"])
    assert {c["gate"] for c in out["checks"]} >= {"G6a", "G7", "G6b"}


def test_a_grounding_failure_now_hides_the_draft_and_shows_the_check_as_failed(
    app_engine: Engine,
    owner_engine: Engine,
    world: World,
    wiring: Wiring,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    monkeypatch.setattr(
        "zyrox.compose.view.grounding_check",
        lambda *_a, **_k: GroundingResult(passed=False, unknown=[]),
    )
    response = client_for(world).get(draft_url(message))
    assert response.status_code == 200
    out = response.json()
    assert out["unavailable"] is True
    assert out["body"] is None
    assert all(f["value"] is None for f in out["facts"])
    g6b = [c for c in out["checks"] if c["gate"] == "G6b"]
    assert len(g6b) == 1
    assert g6b[0]["passed"] is False
    assert SENTINEL_NAME not in response.text


def test_a_refund_that_vanished_from_the_record_is_unavailable_not_an_error(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    system = sentinel_system()
    message = composed(app_engine, owner_engine, world, wiring, system)
    system.refunds.clear()
    response = client_for(world).get(draft_url(message))
    assert response.status_code == 200
    out = response.json()
    assert out["unavailable"] is True
    assert out["body"] is None
    assert SENTINEL_NAME not in response.text


def test_an_order_status_the_template_has_no_word_for_is_unavailable(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    system = sentinel_system()
    message = composed(
        app_engine, owner_engine, world, wiring, system, topic="Orders", intent="ORDER_STATUS"
    )
    owner_ref, order = system.orders[ORDER_A]
    system.orders[ORDER_A] = (owner_ref, order.model_copy(update={"status": "lost_in_transit"}))
    out = get_draft(client_for(world), message)
    assert out["unavailable"] is True
    assert out["body"] is None
    assert "lost" not in json.dumps(out)


# ---- 7. customer system down -------------------------------------------------------------------


def test_a_customer_system_that_is_down_makes_the_draft_unavailable_and_still_answers_200(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    system = sentinel_system()
    message = composed(app_engine, owner_engine, world, wiring, system)
    system.error = psycopg.OperationalError("connection refused")
    response = client_for(world).get(draft_url(message))
    assert response.status_code == 200
    out = response.json()
    assert out["state"] == "draft"
    assert out["unavailable"] is True
    assert out["body"] is None
    assert out["draft_only"] is True
    assert all(f["value"] is None for f in out["facts"])
    assert out["reason_code"] == "within_policy"
    assert out["reason_text"] == (
        "Within the rules, so a draft was written from the customer's record."
    )
    for value in FORBIDDEN:
        assert value not in response.text


def test_a_secret_that_cannot_be_read_is_unavailable_not_a_500(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    wiring.open_error = OSError("secret file not found")
    response = client_for(world).get(draft_url(message))
    assert response.status_code == 200
    assert response.json()["unavailable"] is True
    assert response.json()["body"] is None


def test_nothing_from_an_earlier_look_is_served_after_the_cache_expires(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    system = sentinel_system()
    message = composed(app_engine, owner_engine, world, wiring, system)
    client = client_for(world)
    assert SENTINEL_NAME in get_draft(client, message)["body"]
    system.error = psycopg.OperationalError("connection refused")
    wiring.clock.advance(60)  # inside 5 minutes: the cached record is still fresh
    assert get_draft(client, message)["unavailable"] is False
    wiring.clock.advance(300)  # past 5 minutes
    response = client.get(draft_url(message))
    out = response.json()
    assert out["unavailable"] is True
    assert out["body"] is None
    assert all(f["value"] is None for f in out["facts"])
    assert SENTINEL_NAME not in response.text
    assert "4,321" not in response.text


# ---- 8. cache ----------------------------------------------------------------------------------


def test_a_second_view_inside_five_minutes_opens_the_customer_system_once(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    system = sentinel_system()
    message = composed(app_engine, owner_engine, world, wiring, system)
    client = client_for(world)
    get_draft(client, message)
    assert len(wiring.opened) == 1
    seen = len(system.calls)
    assert seen > 0  # the values are fetched live, not read from our database
    wiring.clock.advance(120)
    get_draft(client, message)
    assert len(wiring.opened) == 1
    assert len(system.calls) == seen
    wiring.clock.advance(181)  # 301 seconds since the first view
    get_draft(client, message)
    assert len(wiring.opened) == 2


def test_the_connection_is_closed_after_each_view(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    system = sentinel_system()
    message = composed(app_engine, owner_engine, world, wiring, system)
    get_draft(client_for(world), message)
    assert system.closed is True


# ---- 10. sign-in and roles ---------------------------------------------------------------------


def test_an_unsigned_request_gets_401(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    assert TestClient(app).get(draft_url(message)).status_code == 401


@pytest.mark.parametrize("role", ["admin", "supervisor", "agent", "reviewer"])
def test_any_signed_in_role_of_the_tenant_gets_the_draft(
    app_engine: Engine,
    owner_engine: Engine,
    world: World,
    wiring: Wiring,
    role: str,
) -> None:
    # Pending-Ajit default (ADR-0026, POC): same visibility as the mail body.
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    out = get_draft(client_for(world, owner_engine, role), message)
    assert out["state"] == "draft"
    assert SENTINEL_NAME in out["body"]


@pytest.mark.parametrize("bad", ["not-a-uuid", "12345", "00000000-0000-0000-0000-00000000000"])
def test_a_bad_id_gets_404_not_found(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring, bad: str
) -> None:
    response = client_for(world).get(draft_url(bad))
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_an_id_that_does_not_exist_gets_404_not_found(world: World, wiring: Wiring) -> None:
    response = client_for(world).get(draft_url(uuid4()))
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


# ---- 11. logs ----------------------------------------------------------------------------------


def test_no_customer_value_or_error_text_reaches_the_logs(
    app_engine: Engine,
    owner_engine: Engine,
    world: World,
    wiring: Wiring,
    caplog: pytest.LogCaptureFixture,
) -> None:
    system = sentinel_system()
    message = composed(app_engine, owner_engine, world, wiring, system)
    client = client_for(world)
    with caplog.at_level(logging.DEBUG):
        assert get_draft(client, message)["unavailable"] is False  # success
        system.error = psycopg.OperationalError(f"refused for {SENTINEL_EMAIL} {SENTINEL_NAME}")
        wiring.clock.advance(301)
        assert get_draft(client, message)["unavailable"] is True  # failure path
    for value in FORBIDDEN:
        assert value not in caplog.text


def test_a_grounding_failure_is_logged_without_the_text(
    app_engine: Engine,
    owner_engine: Engine,
    world: World,
    wiring: Wiring,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    monkeypatch.setattr(
        "zyrox.compose.view.grounding_check",
        lambda *_a, **_k: GroundingResult(passed=False, unknown=[]),
    )
    with caplog.at_level(logging.DEBUG):
        client_for(world).get(draft_url(message))
    for value in FORBIDDEN:
        assert value not in caplog.text


# ---- 12. read-only -----------------------------------------------------------------------------


def test_viewing_a_draft_writes_nothing(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    tables = ("review_items", "draft_replies", "jobs", "audit_events")
    before = {t: count(owner_engine, t, world.tenant) for t in tables}
    item_before = tuple(review_items(owner_engine, world.tenant)[0])
    client = client_for(world)
    get_draft(client, message)
    get_draft(client, message)
    after = {t: count(owner_engine, t, world.tenant) for t in tables}
    # sign-in itself writes audit rows; nothing else may change
    assert {t: n for t, n in after.items() if t != "audit_events"} == {
        t: n for t, n in before.items() if t != "audit_events"
    }
    assert tuple(review_items(owner_engine, world.tenant)[0]) == item_before
    assert outbox_count(owner_engine, world.tenant) == 0


def test_viewing_a_draft_adds_no_audit_row_by_itself(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    client = client_for(world)
    before = count(owner_engine, "audit_events", world.tenant)
    get_draft(client, message)
    assert count(owner_engine, "audit_events", world.tenant) == before


def test_there_is_no_write_route_for_a_draft(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    client = client_for(world)
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)(draft_url(message)).status_code in (404, 405, 403)


# ---- 13. template not usable at view time ------------------------------------------------------


@pytest.mark.parametrize("template_id", ["no_such_template", "../../etc/passwd"])
def test_a_template_that_is_missing_at_view_time_is_unavailable_not_a_500(
    app_engine: Engine, owner_engine: Engine, world: World, wiring: Wiring, template_id: str
) -> None:
    message = composed(app_engine, owner_engine, world, wiring, sentinel_system())
    with owner_engine.begin() as c:
        c.execute(
            text("update draft_replies set template_id = :i where tenant_id = :t"),
            {"i": template_id, "t": world.tenant},
        )
    response = client_for(world).get(draft_url(message))
    assert response.status_code == 200
    out = response.json()
    assert out["unavailable"] is True
    assert out["body"] is None
    assert all(f["value"] is None for f in out["facts"])
    assert SENTINEL_NAME not in response.text


def test_an_api_path_for_the_message_is_under_the_versioned_prefix() -> None:
    assert draft_url("x").startswith(f"{API}/messages/")
