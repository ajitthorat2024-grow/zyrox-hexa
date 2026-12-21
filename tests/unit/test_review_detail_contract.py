"""PR 5 (.claude/reports/plan-pr5-review-detail.md, acceptance 1): the detail contract, no database.

Spec: docs/03-api-contract.md line 55, ADR-0026. Defaults (decisions-log): `confidence` is null
when nothing was measured (never 0); `draft.body` and `fact.value` are null when unavailable.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from apps.api import schemas as s
from apps.api.main import app

DETAIL = "/api/v1/review-items/{id}"


def _detail(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "r1",
        "customer_name": "Asha Invented",
        "channel": "email",
        "subject": "Where is my refund",
        "reason_code": "refund_overdue",
        "reason_text": "A person checks it.",
        "age_s": 5,
        "version": 1,
        "confidence": 0.9,
        "trace_id": "trace-1",
        "message": {"from_email": "asha@example.test", "body_text": "Hello"},
        "draft": {"body": "Hi", "state": "draft", "unavailable": False},
        "facts": [{"label": "Refund amount", "value": "x", "source": "refunds RF-1 · amount"}],
        "documents": [],
        "checks": [{"gate": "G6b", "name": "grounding", "passed": True}],
    }
    return {**base, **over}


def test_a_detail_with_a_draft_is_accepted() -> None:
    out = s.ReviewItemDetail(**_detail())
    draft = out.model_dump()["draft"]
    assert draft == {"body": "Hi", "state": "draft", "unavailable": False}


def test_an_unavailable_draft_has_no_body_and_facts_have_no_values() -> None:
    out = s.ReviewItemDetail(
        **_detail(
            draft={"body": None, "state": "draft", "unavailable": True},
            facts=[{"label": "Refund amount", "value": None, "source": "refunds RF-1 · amount"}],
            checks=[],
        )
    )
    assert out.draft.body is None
    assert out.facts[0].value is None


def test_confidence_may_be_null_for_not_measured() -> None:
    assert s.ReviewItemDetail(**_detail(confidence=None)).confidence is None


@pytest.mark.parametrize("state", ["draft", "person", "none"])
def test_the_three_draft_states_are_accepted(state: str) -> None:
    body = None if state != "draft" else "Hi"
    out = s.ReviewItemDetail(**_detail(draft={"body": body, "state": state, "unavailable": False}))
    assert out.model_dump()["draft"]["state"] == state


def test_an_unknown_draft_state_is_rejected() -> None:
    with pytest.raises(ValidationError):
        s.ReviewItemDetail(**_detail(draft={"body": None, "state": "sent", "unavailable": False}))


def test_a_draft_must_say_whether_it_is_unavailable() -> None:
    with pytest.raises(ValidationError):
        s.ReviewItemDetail(**_detail(draft={"body": "Hi", "state": "draft"}))


def test_a_detail_still_carries_every_list_field() -> None:
    fields = set(s.ReviewItemDetail.model_fields)
    assert set(s.ReviewItem.model_fields) <= fields
    assert {"confidence", "trace_id", "message", "draft", "facts", "documents", "checks"} <= fields


def test_the_detail_route_is_documented_with_its_operation_id_and_error_shape() -> None:
    get = app.openapi()["paths"][DETAIL]["get"]
    assert get["operationId"] == "get_review_items_id"
    assert "4XX" in get["responses"] or "404" in get["responses"]
    ok = get["responses"]["200"]["content"]["application/json"]["schema"]
    assert ok["$ref"].endswith("/ReviewItemDetail")


def test_the_openapi_schema_marks_nullable_fields() -> None:
    schemas = app.openapi()["components"]["schemas"]

    def nullable(node: dict[str, Any]) -> bool:
        return any(part.get("type") == "null" for part in node.get("anyOf", []))

    assert nullable(schemas["ReviewItemDetail"]["properties"]["confidence"])
    assert nullable(schemas["Draft"]["properties"]["body"])
    assert nullable(schemas["Fact"]["properties"]["value"])


def test_the_detail_is_a_real_route_not_the_501_stub() -> None:
    web = TestClient(app)
    assert web.get(DETAIL.format(id="abc")).status_code == 401  # sign-in is checked first


def test_approve_reject_and_assign_are_still_stubs() -> None:
    web = TestClient(app)
    assert web.post("/api/v1/review-items/abc/approve", json={"version": 1}).status_code == 501
    assert (
        web.post("/api/v1/review-items/abc/reject", json={"version": 1, "reason": "x"}).status_code
        == 501
    )
    assert web.post("/api/v1/review-items/abc/assign", json={"version": 1}).status_code == 501
