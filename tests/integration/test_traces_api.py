# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 7 (.claude/reports/plan-pr7-traces.md): GET /traces/{trace_id} is real.

Spec: docs/03-api-contract.md (Audit, S7), CLAUDE.md rules 5 and 8. Defaults taken (a later change
shows up as a failing test):
- The trace is built from this tenant's audit_events rows of one trace id, oldest first, max 200.
- admin, supervisor and agent may read it (`traces:read`); reviewer and ml_lead get 403; no session
  is 401. The 403 code is the repo's existing `forbidden` (the plan says `forbidden_role`; the
  repo's dependency in apps/api/deps.py is what answers, so the repo wins and it is reported).
- No rows (unknown id, or another tenant's id) is 404 `not_found`, with the same body for both.
- `customer` is the customer_ref id only, never a display name (privacy: Ajit to confirm).
- Step text is a fixed phrase plus whitelisted scalars (gate, mode, result, duration_ms). Other
  detail keys, subject ids and actor names never appear. Unknown actions are "Other step".
- Reading writes no audit row and logs no marker text.
"""

import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.audit_helpers import add_event, all_audit_text
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.helpers import API, Person, sign_in_fully

Make = Callable[..., tuple[Person, TestClient]]
BASE = datetime(2026, 3, 10, 9, 0, 0, tzinfo=UTC)
MARKER = "SECRET-BODY.example"
CUSTOMER = "cust-trace-77"


@pytest.fixture
def desk(make_person: Callable[..., Person]) -> Iterator[Make]:
    def make(role: str = "admin") -> tuple[Person, TestClient]:
        person = make_person(role=role)
        client = TestClient(app)
        sign_in_fully(client, person)
        return person, client

    yield make


def url(trace: str) -> str:
    return f"{API}/traces/{trace}"


def new_trace() -> str:
    return f"trace-{uuid4().hex[:10]}"


def ev(owner: Engine, tenant: Any, trace: str, ms: int, action: str, **kw: Any) -> int:
    return add_event(
        owner, tenant, when=BASE + timedelta(milliseconds=ms), action=action, trace_id=trace, **kw
    )


def seed_flow(owner: Engine, tenant: Any, trace: str) -> None:
    ev(owner, tenant, trace, 0, "ingest.received", detail={"customer_ref": CUSTOMER})
    ev(owner, tenant, trace, 400, "message.classified", detail={"topic": "refund"})
    ev(
        owner,
        tenant,
        trace,
        1500,
        "compose.decided",
        detail={
            "mode": "auto_send",
            "manifest_id": "man-9",
            "policy_version": "pol-4",
            "model_version": "qwen-example-1",
        },
    )


# ---- 1, 2: shape, order, top fields -----------------------------------------------------


def test_a_known_trace_has_steps_in_time_order_with_offsets_from_zero(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    trace = new_trace()
    # inserted out of order on purpose: the answer is ordered by time, not by insertion
    ev(owner_engine, person.tenant_id, trace, 1500, "compose.decided", detail={"mode": "auto_send"})
    ev(owner_engine, person.tenant_id, trace, 0, "ingest.received")
    ev(owner_engine, person.tenant_id, trace, 400, "message.classified")
    response = client.get(url(trace))
    assert response.status_code == 200, response.text
    assert response.headers.get("X-Trace-Id")
    body = response.json()
    assert body["trace_id"] == trace
    offsets = [s["offset_ms"] for s in body["steps"]]
    assert offsets == [0, 400, 1500]
    assert body["total_ms"] == offsets[-1] == 1500
    assert [s["name"] for s in body["steps"]] == ["Email received", "Classified", "Reply decided"]
    assert [s["status"] for s in body["steps"]] == ["info", "ai", "ai"]


def test_top_fields_come_from_the_events_and_absent_ones_are_empty_strings(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    trace = new_trace()
    seed_flow(owner_engine, person.tenant_id, trace)
    body = client.get(url(trace)).json()
    assert body["customer"] == CUSTOMER and body["topic"] == "refund"
    assert body["started_at"].startswith("2026-03-10T09:00:00")
    assert body["manifest_id"] == "man-9" and body["policy_version"] == "pol-4"
    assert body["model_version"] == "qwen-example-1"
    assert body["kms_key_alias"]
    bare = new_trace()
    ev(owner_engine, person.tenant_id, bare, 0, "ingest.received")
    empty = client.get(url(bare)).json()
    for key in ("customer", "topic", "manifest_id", "policy_version", "model_version"):
        assert empty[key] == "", key


def test_the_customer_is_the_id_only_never_a_display_name(desk: Make, owner_engine: Engine) -> None:
    # privacy: Ajit to confirm. Default taken: ids not names (CLAUDE.md rule 5).
    person, client = desk("admin")
    trace = new_trace()
    ev(
        owner_engine,
        person.tenant_id,
        trace,
        0,
        "ingest.received",
        detail={"customer_ref": CUSTOMER, "customer_name": "Zed Quillfeather"},
    )
    response = client.get(url(trace))
    assert response.json()["customer"] == CUSTOMER
    assert "Zed Quillfeather" not in response.text


# ---- 3, 4: not found --------------------------------------------------------------------


def test_an_unknown_trace_id_is_404_not_found(desk: Make) -> None:
    _, client = desk("admin")
    response = client.get(url("trace-does-not-exist"))
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_another_tenants_trace_id_is_404_with_the_same_body_as_unknown(
    desk: Make, owner_engine: Engine
) -> None:
    a, ca = desk("admin")
    b, _ = desk("admin")
    trace = new_trace()
    seed_flow(owner_engine, b.tenant_id, trace)
    other = ca.get(url(trace))
    unknown = ca.get(url(new_trace()))
    assert other.status_code == unknown.status_code == 404
    assert other.json() == unknown.json()
    assert a.tenant_id != b.tenant_id


def test_a_trace_id_longer_than_100_characters_is_refused(desk: Make) -> None:
    _, client = desk("admin")
    assert client.get(url("x" * 101)).status_code == 422
    assert client.get(url("x" * 100)).status_code == 404


# ---- 5: who may read --------------------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "supervisor", "agent"])
def test_admin_supervisor_and_agent_may_read_a_trace(
    desk: Make, owner_engine: Engine, role: str
) -> None:
    person, client = desk(role)
    trace = new_trace()
    seed_flow(owner_engine, person.tenant_id, trace)
    assert client.get(url(trace)).status_code == 200


@pytest.mark.parametrize("role", ["reviewer", "ml_lead"])
def test_reviewer_and_ml_lead_get_403(desk: Make, owner_engine: Engine, role: str) -> None:
    person, client = desk(role)
    trace = new_trace()
    seed_flow(owner_engine, person.tenant_id, trace)
    response = client.get(url(trace))
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "forbidden"


def test_no_session_is_401() -> None:
    assert TestClient(app).get(url("trace-anything")).status_code == 401


# ---- 6, 7, 8: what the steps may say ----------------------------------------------------


def test_text_planted_in_other_detail_keys_never_reaches_the_response(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    trace = new_trace()
    leaky = {
        "mode": "auto_send",
        "customer_ref": CUSTOMER,
        "body": MARKER,
        "subject": MARKER,
        "prompt": MARKER,
        "output": MARKER,
        "reason": MARKER,
        "from_addr": MARKER,
    }
    ev(owner_engine, person.tenant_id, trace, 0, "ingest.received", detail=leaky)
    ev(owner_engine, person.tenant_id, trace, 100, "compose.decided", detail=leaky)
    ev(
        owner_engine,
        person.tenant_id,
        trace,
        200,
        "review.approved",
        actor_kind="user",
        subject_id=MARKER,
        detail=leaky,
    )
    response = client.get(url(trace))
    assert response.status_code == 200
    assert MARKER not in response.text


def test_an_unknown_action_is_other_step_with_no_raw_code_or_detail(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    trace = new_trace()
    ev(
        owner_engine,
        person.tenant_id,
        trace,
        0,
        "weird.internal_action_xyz",
        detail={"note": MARKER, "mode": "auto_send"},
    )
    response = client.get(url(trace))
    (step,) = response.json()["steps"]
    assert step["name"] == "Other step" and step["status"] == "info"
    assert "weird" not in response.text and "internal_action_xyz" not in response.text
    assert MARKER not in response.text


def test_the_decision_step_says_auto_send_or_needs_approval(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    auto, held = new_trace(), new_trace()
    ev(owner_engine, person.tenant_id, auto, 0, "compose.decided", detail={"mode": "auto_send"})
    ev(owner_engine, person.tenant_id, held, 0, "compose.decided", detail={"mode": "draft"})
    (a,) = client.get(url(auto)).json()["steps"]
    (h,) = client.get(url(held)).json()["steps"]
    assert a["name"] == "Reply decided" and "Auto-send" in a["detail"]
    assert h["name"] == "Reply decided" and "Needs approval" in h["detail"]


def test_known_actions_map_to_their_fixed_names_and_statuses(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    trace = new_trace()
    t = person.tenant_id
    ev(owner_engine, t, trace, 0, "send.blocked", result="blocked", detail={"gate": "G6b"})
    ev(owner_engine, t, trace, 10, "review.approved", actor_kind="user")
    ev(owner_engine, t, trace, 20, "message.escalated", actor_kind="user")
    names = [(s["name"], s["status"]) for s in client.get(url(trace)).json()["steps"]]
    assert names == [
        ("Send blocked", "blocked"),
        ("Approved by a person", "ok"),
        ("Sent to a person", "info"),
    ]


def test_gate_passes_through_when_present_and_is_null_otherwise(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    trace = new_trace()
    with owner_engine.begin() as c:
        for ms, action, gate in ((0, "ingest.received", "G1"), (50, "message.classified", None)):
            c.execute(
                text(
                    "insert into audit_events (tenant_id, at, actor_kind, action, result,"
                    " trace_id, gate, detail) values (:t, :at, 'system', :a, 'ok', :tr, :g,"
                    " '{}'::jsonb)"
                ),
                {
                    "t": person.tenant_id,
                    "at": BASE + timedelta(milliseconds=ms),
                    "a": action,
                    "tr": trace,
                    "g": gate,
                },
            )
        c.execute(
            text(
                "insert into audit_events (tenant_id, at, actor_kind, action, result,"
                " trace_id, gate, detail) values (:t, :at, 'system', 'send.blocked',"
                " 'blocked', :tr, 'G6b', '{}'::jsonb)"
            ),
            {"t": person.tenant_id, "at": BASE + timedelta(milliseconds=90), "tr": trace},
        )
    steps = client.get(url(trace)).json()["steps"]
    assert [s["gate"] for s in steps] == ["G1", None, "G6b"]


# ---- 9: read-only and quiet -------------------------------------------------------------


def test_reading_a_trace_writes_no_audit_row(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    trace = new_trace()
    seed_flow(owner_engine, person.tenant_id, trace)

    def count() -> int:
        with owner_engine.connect() as c:
            return int(
                c.execute(
                    text("select count(*) from audit_events where tenant_id = :t"),
                    {"t": person.tenant_id},
                ).scalar_one()
            )

    before, before_text = count(), all_audit_text(owner_engine, person.tenant_id)
    assert client.get(url(trace)).status_code == 200
    assert client.get(url(new_trace())).status_code == 404
    assert count() == before
    assert all_audit_text(owner_engine, person.tenant_id) == before_text


def test_no_log_line_has_the_marker_or_the_customer_ref(
    desk: Make, owner_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    person, client = desk("admin")
    trace = new_trace()
    ev(
        owner_engine,
        person.tenant_id,
        trace,
        0,
        "compose.decided",
        detail={"mode": "auto_send", "customer_ref": CUSTOMER, "body": MARKER},
    )
    with caplog.at_level(logging.DEBUG):
        assert client.get(url(trace)).status_code == 200
    assert MARKER not in caplog.text
    assert CUSTOMER not in caplog.text


# ---- 10: cap ----------------------------------------------------------------------------


def test_more_than_200_events_are_capped_at_200(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    trace = new_trace()
    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into audit_events (tenant_id, at, actor_kind, action, result, trace_id,"
                " detail) select :t, :at + (g * interval '1 millisecond'), 'system',"
                " 'message.classified', 'ok', :tr, '{}'::jsonb from generate_series(0, 249) g"
            ),
            {"t": person.tenant_id, "at": BASE, "tr": trace},
        )
    body = client.get(url(trace)).json()
    assert len(body["steps"]) == 200
    assert body["steps"][0]["offset_ms"] == 0
    assert body["total_ms"] == 199  # the first 200 by time, not the last
