# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 4 (.claude/reports/plan-pr4-escalate-aiops.md): `GET /aiops/health` is real.

Defaults taken (decisions-log 2026-12-21; a later change shows up as a failing test):
- Admin only (`ai:read`, same as /ai-ops); every other role 403, signed out 401.
- Every field is nullable. null means "not measured"; the API never invents a 0 or "".
- gold_accuracy_pct is the newest `eval_runs.accuracy` x 100 (one decimal, any source);
  model_version is the `model` of the newest `llm_calls` row;
  model_version looks only at the last 24 hours;
  gold_accuracy_pct ignores age. Both read only the signed-in tenant.
- avg_email_reply_s, guardrail_blocks_today, drift, gpu_cost_today and gpu_budget_today have no
  source, so they are always null.
"""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.helpers import API, Person, sign_in_fully

URL = f"{API}/aiops/health"
KEYS = {
    "gold_accuracy_pct",
    "avg_email_reply_s",
    "guardrail_blocks_today",
    "model_version",
    "drift",
    "gpu_cost_today",
    "gpu_budget_today",
}
NO_SOURCE = KEYS - {"gold_accuracy_pct", "model_version"}
Make = Callable[..., tuple[Person, TestClient]]


@pytest.fixture
def desk(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Make]:
    tenants: list[UUID] = []

    def make(role: str = "admin") -> tuple[Person, TestClient]:
        person = make_person(role=role)
        tenants.append(person.tenant_id)
        client = TestClient(app)
        sign_in_fully(client, person)
        return person, client

    try:
        yield make
    finally:
        with owner_engine.begin() as c:
            for t in tenants:
                for table in ("llm_calls", "eval_runs"):
                    c.execute(
                        text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                        {"t": t},
                    )


def add_eval(owner: Engine, tenant: UUID, accuracy: float, when: datetime | None = None) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into eval_runs (tenant_id, labelled, accuracy, created_at)"
                " values (:t, 20, :a, coalesce(:w, now()))"
            ),
            {"t": tenant, "a": accuracy, "w": when},
        )


def add_call(owner: Engine, tenant: UUID, model: str, when: datetime | None = None) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into llm_calls (tenant_id, mailbox_type, prompt_id, prompt_version,"
                " model, latency_ms, result, created_at) values (:t, 'company', 'classify',"
                " 1, :m, 5, 'ok', coalesce(:w, now()))"
            ),
            {"t": tenant, "m": model, "w": when},
        )


def health(client: TestClient) -> dict[str, object]:
    response = client.get(URL)
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def test_with_no_data_every_field_is_null(desk: Make) -> None:
    _, client = desk("admin")
    body = health(client)
    assert set(body) == KEYS
    assert all(value is None for value in body.values()), body


def test_the_newest_evaluation_and_model_are_reported(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    now = datetime.now(UTC)
    add_eval(owner_engine, person.tenant_id, 0.5, now - timedelta(hours=3))
    add_eval(owner_engine, person.tenant_id, 0.8, now - timedelta(hours=1))
    add_call(owner_engine, person.tenant_id, "qwen-old-test", now - timedelta(hours=5))
    add_call(owner_engine, person.tenant_id, "qwen-new-test", now - timedelta(hours=1))
    body = health(client)
    assert body["gold_accuracy_pct"] == 80.0
    assert body["model_version"] == "qwen-new-test"
    for key in NO_SOURCE:
        assert body[key] is None, key


def test_accuracy_is_rounded_to_one_decimal(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    add_eval(owner_engine, person.tenant_id, 0.8333)
    assert health(client)["gold_accuracy_pct"] == 83.3


def test_llm_calls_older_than_24_hours_are_ignored(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    add_call(
        owner_engine, person.tenant_id, "qwen-stale-test", datetime.now(UTC) - timedelta(hours=30)
    )
    assert health(client)["model_version"] is None


def test_an_old_evaluation_still_shows(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    add_eval(owner_engine, person.tenant_id, 0.9, datetime.now(UTC) - timedelta(days=10))
    assert health(client)["gold_accuracy_pct"] == 90.0


def test_another_tenants_rows_are_ignored(desk: Make, owner_engine: Engine) -> None:
    _, client = desk("admin")
    other, _ = desk("admin")
    add_eval(owner_engine, other.tenant_id, 0.9)
    add_call(owner_engine, other.tenant_id, "qwen-other-test")
    body = health(client)
    assert body["gold_accuracy_pct"] is None and body["model_version"] is None


@pytest.mark.parametrize("role", ["supervisor", "agent", "reviewer"])
def test_non_admin_roles_get_403(desk: Make, role: str) -> None:
    _, client = desk(role)
    assert client.get(URL).status_code == 403


def test_signed_out_is_401() -> None:
    assert TestClient(app).get(URL).status_code == 401


def test_the_schema_makes_every_health_field_nullable_and_escalate_keeps_204() -> None:
    schema = app.openapi()
    fields = schema["components"]["schemas"]["AiHealth"]["properties"]
    for name in KEYS:
        text_form = str(fields[name])
        assert "null" in text_form, f"{name} must be nullable: {fields[name]}"
    escalate = schema["paths"]["/api/v1/messages/{id}/escalate"]["post"]["responses"]
    assert "204" in escalate
