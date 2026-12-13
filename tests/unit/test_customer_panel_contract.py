"""M4.5c: the customer panel's API contract is real, documented and in sync (no database)."""

from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from apps.api.main import app

ROOT = Path(__file__).resolve().parents[2]
SOURCES = "/api/v1/customer-sources"
TEST_PATH = "/api/v1/customer-sources/{id}/test"


def resolve(schema: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        node = schema["components"]["schemas"][node["$ref"].rsplit("/", 1)[1]]
    return node


def properties(schema: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    node = resolve(schema, node)
    if "anyOf" in node:  # optional wrapper
        for option in node["anyOf"]:
            if option.get("type") != "null":
                return properties(schema, option)
    props: dict[str, Any] = node.get("properties", {})
    return props


def response_of(schema: dict[str, Any], path: str, method: str) -> dict[str, Any]:
    ok = schema["paths"][path][method]["responses"]["200"]["content"]["application/json"]
    return resolve(schema, ok["schema"])


def test_the_customer_sources_routes_are_real_not_stubs() -> None:
    # A stub answers 501 to anyone; a real route checks the sign-in first.
    web = TestClient(app)
    assert web.get(f"{SOURCES}").status_code == 401
    assert web.post("/api/v1/customer-sources/" + str(uuid4()) + "/test").status_code in (401, 403)


def test_the_operations_have_their_expected_ids() -> None:
    schema = app.openapi()
    assert schema["paths"][SOURCES]["get"]["operationId"] == "get_customer_sources"
    assert schema["paths"][TEST_PATH]["post"]["operationId"] == "post_customer_sources_id_test"


def test_the_other_customer_source_stubs_stay() -> None:
    schema = app.openapi()
    assert "post" in schema["paths"][SOURCES]
    assert "post" in schema["paths"]["/api/v1/customer-sources/test"]  # S9, not part of M4.5
    assert "delete" in schema["paths"]["/api/v1/customer-sources/{id}"]


def test_the_message_detail_customer_has_the_panel_fields() -> None:
    schema = app.openapi()
    detail = properties(schema, {"$ref": "#/components/schemas/MessageDetail"})
    customer = properties(schema, detail["customer"])
    assert {"id", "display", "match_method", "summary", "owner_verified", "refund"} <= set(customer)
    refund = properties(schema, customer["refund"])
    assert {"refund_id", "amount", "currency", "status", "expected_by"} <= set(refund)


def test_the_test_endpoint_answers_ok_and_named_checks() -> None:
    schema = app.openapi()
    body = response_of(schema, TEST_PATH, "post")
    assert {"ok", "checks"} <= set(body["properties"])
    checks = resolve(schema, body["properties"]["checks"])
    item = properties(schema, checks["items"])
    assert {"name", "passed"} <= set(item)
    responses = schema["paths"][TEST_PATH]["post"]["responses"]
    assert "403" in responses or "4XX" in responses


def test_the_list_items_match_the_contract() -> None:
    schema = app.openapi()
    page = response_of(schema, SOURCES, "get")
    item = properties(schema, resolve(schema, page["properties"]["items"])["items"])
    assert {"id", "type", "display", "status", "customer_count", "last_sync_at"} <= set(item)
    assert not {"secret_ref", "mapping", "password", "secret"} & set(item)


def test_the_typed_dashboard_client_knows_the_new_fields() -> None:
    ts = (ROOT / "apps" / "dashboard" / "src" / "api" / "schema.ts").read_text(encoding="utf-8")
    assert "post_customer_sources_id_test" in ts
    assert "owner_verified" in ts
    assert "refund_id" in ts


def test_the_api_contract_document_describes_the_panel() -> None:
    doc = (ROOT / "docs" / "03-api-contract.md").read_text(encoding="utf-8")
    message_row = next(
        line for line in doc.splitlines() if line.startswith("| GET | `/messages/{id}`")
    )
    assert "owner_verified" in message_row
    assert "refund" in message_row
    test_row = next(line for line in doc.splitlines() if "/customer-sources/{id}/test" in line)
    assert "checks" in test_row
    assert "Customer system unavailable" in doc
    assert "Possible match, not verified" in doc
