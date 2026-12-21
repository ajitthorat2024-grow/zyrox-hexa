# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 7: one trace id string used in two tenants; each tenant sees only its own steps.

Spec: CLAUDE.md rule 1; plan-pr7-traces.md isolation paragraph.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.audit_helpers import add_event
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.helpers import API, Person, sign_in_fully
from zyrox.common.db import tenant_session

BASE = datetime(2026, 3, 10, 9, 0, 0, tzinfo=UTC)


def two_admins(make_person: Callable[..., Person]) -> tuple[Person, Person, TestClient, TestClient]:
    a, b = make_person(role="admin"), make_person(role="admin")
    ca, cb = TestClient(app), TestClient(app)
    sign_in_fully(ca, a)
    sign_in_fully(cb, b)
    return a, b, ca, cb


def test_the_same_trace_id_in_two_tenants_shows_each_only_its_own_steps(
    make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    a, b, ca, cb = two_admins(make_person)
    trace = f"trace-shared-{uuid4().hex[:6]}"
    add_event(owner_engine, a.tenant_id, when=BASE, action="ingest.received", trace_id=trace)
    add_event(
        owner_engine,
        a.tenant_id,
        when=BASE + timedelta(seconds=1),
        action="message.classified",
        trace_id=trace,
    )
    add_event(
        owner_engine,
        b.tenant_id,
        when=BASE + timedelta(hours=1),
        action="send.blocked",
        result="blocked",
        trace_id=trace,
    )
    body_a = ca.get(f"{API}/traces/{trace}").json()
    body_b = cb.get(f"{API}/traces/{trace}").json()
    assert [s["name"] for s in body_a["steps"]] == ["Email received", "Classified"]
    assert [s["name"] for s in body_b["steps"]] == ["Send blocked"]
    assert body_b["started_at"].startswith("2026-03-10T10:00")
    assert body_b["total_ms"] == 0


def test_a_trace_that_exists_only_in_tenant_b_is_404_for_tenant_a_and_identical_to_unknown(
    make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    _, b, ca, cb = two_admins(make_person)
    trace = f"trace-only-b-{uuid4().hex[:6]}"
    add_event(owner_engine, b.tenant_id, when=BASE, trace_id=trace)
    assert cb.get(f"{API}/traces/{trace}").status_code == 200
    seen = ca.get(f"{API}/traces/{trace}")
    unknown = ca.get(f"{API}/traces/trace-never-{uuid4().hex[:6]}")
    assert seen.status_code == 404
    assert seen.json() == unknown.json()


def test_the_app_role_in_tenant_a_cannot_select_tenant_b_trace_rows(
    make_person: Callable[..., Person], owner_engine: Engine, app_engine: Engine
) -> None:
    a, b, _, _ = two_admins(make_person)
    trace = f"trace-rls-{uuid4().hex[:6]}"
    add_event(owner_engine, b.tenant_id, when=BASE, trace_id=trace)
    with tenant_session(app_engine, a.tenant_id) as s:
        count = s.execute(
            text("select count(*) from audit_events where trace_id = :t"), {"t": trace}
        ).scalar_one()
    assert count == 0
