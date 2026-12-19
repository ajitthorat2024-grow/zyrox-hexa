"""PR-C: the review-items list contract and the generated client stay in sync (no database)."""

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from apps.api.main import app

ROOT = Path(__file__).resolve().parents[2]
LIST = "/api/v1/review-items"
ITEM_FIELDS = {
    "id",
    "customer_name",
    "channel",
    "subject",
    "reason_code",
    "reason_text",
    "age_s",
    "version",
}


def _ref(node: dict[str, Any]) -> dict[str, Any]:
    schema = app.openapi()
    while "$ref" in node:
        node = schema["components"]["schemas"][node["$ref"].rsplit("/", 1)[1]]
    return node


def test_the_list_keeps_its_operation_id_and_query_parameters() -> None:
    get = app.openapi()["paths"][LIST]["get"]
    assert get["operationId"] == "get_review_items"
    assert {p["name"] for p in get["parameters"]} == {"status", "cursor", "limit"}


def test_the_list_answers_a_page_of_review_items() -> None:
    ok = app.openapi()["paths"][LIST]["get"]["responses"]["200"]["content"]["application/json"]
    page = _ref(ok["schema"])
    assert {"items", "next_cursor"} <= set(page["properties"])
    item = _ref(page["properties"]["items"]["items"])
    assert set(item["properties"]) == ITEM_FIELDS


def test_the_list_documents_its_error_shape() -> None:
    responses = app.openapi()["paths"][LIST]["get"]["responses"]
    assert "4XX" in responses or "422" in responses


def test_the_list_and_the_count_are_real_routes_that_check_the_sign_in() -> None:
    web = TestClient(app)
    assert web.get(LIST).status_code == 401
    assert web.get(f"{LIST}?status=pending&limit=5").status_code == 401
    assert web.get(f"{LIST}/count").status_code == 401


def test_the_decision_routes_are_still_stubs() -> None:
    web = TestClient(app)
    assert web.post(f"{LIST}/abc/approve", json={"version": 1}).status_code == 501
    assert web.post(f"{LIST}/abc/reject", json={"version": 1, "reason": "x"}).status_code == 501
    assert web.post(f"{LIST}/abc/assign", json={"version": 1}).status_code == 501


def test_the_generated_dashboard_client_matches_the_list_schema() -> None:
    text = (ROOT / "apps" / "dashboard" / "src" / "api" / "schema.ts").read_text(encoding="utf-8")
    start = text.index("    get_review_items: {")
    block = text[start : start + 1200]
    for name in ("status?", "cursor?", "limit?"):
        assert name in block
    item = text[text.index("    ReviewItem: {") :][:600]
    for field in ITEM_FIELDS:
        assert f"{field}:" in item
