from fastapi.testclient import TestClient

from apps.api.main import app


def test_healthz_returns_ok() -> None:
    response = TestClient(app).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_unbuilt_routes_say_so_instead_of_inventing_data() -> None:
    client = TestClient(app)
    assert client.get("/api/v1/conversations/stats").status_code == 501
    assert client.get("/api/v1/aiops/health").status_code == 401  # real now (PR 4), needs sign-in
    assert client.post("/api/v1/conversations/abc/resolve").status_code == 501


def test_the_schema_declares_list_filters() -> None:
    parameters = app.openapi()["paths"]["/api/v1/audit-events"]["get"]["parameters"]
    assert {p["name"] for p in parameters} == {
        "channel",
        "result",
        "from",
        "to",
        "q",
        "cursor",
        "limit",
    }
