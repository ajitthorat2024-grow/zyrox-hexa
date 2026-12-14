"""M5.2d: the draft endpoint's API contract is real, documented and in sync (no database).

Plan acceptance 14: `openapi.json` and the generated `schema.ts` hold `get_messages_id_draft`.
"""

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from apps.api.main import app

ROOT = Path(__file__).resolve().parents[2]
PATH = "/api/v1/messages/{id}/draft"


def schema_of(name: str, spec: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = spec["components"]["schemas"][name]
    return found


def test_the_route_is_in_the_live_openapi_with_the_agreed_operation_id() -> None:
    operation = app.openapi()["paths"][PATH]["get"]
    assert operation["operationId"] == "get_messages_id_draft"
    assert operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/MessageDraft"
    )


def test_the_route_only_reads() -> None:
    assert set(app.openapi()["paths"][PATH]) == {"get"}


def test_the_committed_openapi_file_is_current() -> None:
    committed = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    assert committed["paths"][PATH]["get"]["operationId"] == "get_messages_id_draft"
    assert committed["components"]["schemas"]["MessageDraft"] == schema_of(
        "MessageDraft", app.openapi()
    )


def test_the_generated_dashboard_types_have_the_operation_and_the_schema() -> None:
    types = (ROOT / "apps" / "dashboard" / "src" / "api" / "schema.ts").read_text(encoding="utf-8")
    assert "get_messages_id_draft" in types
    assert "MessageDraft:" in types


def test_the_response_has_the_agreed_fields_and_no_sent_field() -> None:
    props = set(schema_of("MessageDraft", app.openapi())["properties"])
    assert props >= {
        "state",
        "draft_only",
        "review_status",
        "mode",
        "reason_code",
        "reason_text",
        "confidence",
        "intent",
        "topic",
        "policy_version",
        "template_id",
        "template_version",
        "unavailable",
        "body",
        "facts",
        "checks",
        "trace_id",
    }
    assert "sent" not in props


def test_the_state_is_one_of_draft_person_none() -> None:
    state = schema_of("MessageDraft", app.openapi())["properties"]["state"]
    assert set(state["enum"]) == {"draft", "person", "none"}


def test_the_api_contract_document_lists_the_endpoint() -> None:
    doc = (ROOT / "docs" / "03-api-contract.md").read_text(encoding="utf-8")
    assert "/messages/{id}/draft" in doc


def test_an_unsigned_request_gets_401_before_anything_else() -> None:
    response = TestClient(app).get(f"/api/v1/messages/{uuid4()}/draft")
    assert response.status_code == 401
