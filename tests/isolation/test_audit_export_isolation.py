# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 6: the audit list, the CSV export and the `audit.exported` row never cross tenants.

Spec: CLAUDE.md rule 1; plan-pr6-audit.md isolation paragraph.
"""

from collections.abc import Callable
from datetime import date, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from apps.api.main import app
from tests.integration.audit_helpers import (
    add_event,
    all_audit_text,
    at,
    exported_rows,
    ist_today,
    parse_csv,
)
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.helpers import API, Person, sign_in_fully
from zyrox.common.db import tenant_session

D = date(2026, 3, 10)
PARAMS = {"from": "2026-03-10", "to": "2026-03-10"}


def two_admins(make_person: Callable[..., Person]) -> tuple[Person, Person, TestClient, TestClient]:
    a, b = make_person(role="admin"), make_person(role="admin")
    ca, cb = TestClient(app), TestClient(app)
    sign_in_fully(ca, a)
    sign_in_fully(cb, b)
    return a, b, ca, cb


def test_neither_tenant_sees_the_others_rows_in_list_or_export(
    make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    a, b, ca, cb = two_admins(make_person)
    ta, tb = f"trace-a-{uuid4().hex[:6]}", f"trace-b-{uuid4().hex[:6]}"
    add_event(owner_engine, a.tenant_id, when=at(D), trace_id=ta, subject_id="only-a")
    add_event(owner_engine, b.tenant_id, when=at(D), trace_id=tb, subject_id="only-b")
    list_a = ca.get(f"{API}/audit-events", params=PARAMS).json()["items"]
    list_b = cb.get(f"{API}/audit-events", params=PARAMS).json()["items"]
    assert [r["trace_id"] for r in list_a] == [ta]
    assert [r["trace_id"] for r in list_b] == [tb]
    csv_a = ca.get(f"{API}/audit-events/export.csv", params=PARAMS).text
    csv_b = cb.get(f"{API}/audit-events/export.csv", params=PARAMS).text
    assert "only-a" in csv_a and "only-b" not in csv_a and tb not in csv_a
    assert "only-b" in csv_b and "only-a" not in csv_b and ta not in csv_b
    assert [r["subject_id"] for r in parse_csv(csv_a)[1]] == ["only-a"]


def test_searching_for_the_other_tenants_trace_id_finds_nothing(
    make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    a, b, ca, _ = two_admins(make_person)
    add_event(owner_engine, b.tenant_id, when=at(D), trace_id="trace-only-b-1")
    assert (
        ca.get(f"{API}/audit-events", params={**PARAMS, "q": "trace-only-b-1"}).json()["items"]
        == []
    )
    _, rows = parse_csv(
        ca.get(f"{API}/audit-events/export.csv", params={**PARAMS, "q": "trace-only-b-1"}).text
    )
    assert rows == []
    assert a.tenant_id != b.tenant_id


def test_a_cursor_from_tenant_b_is_useless_in_tenant_a(
    make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    a, b, ca, cb = two_admins(make_person)
    for n in range(3):
        add_event(owner_engine, a.tenant_id, when=at(D, 9 + n), trace_id=f"ta-{n}")
        add_event(owner_engine, b.tenant_id, when=at(D, 9 + n), trace_id=f"tb-{n}")
    page_b = cb.get(f"{API}/audit-events", params={**PARAMS, "limit": 1}).json()
    assert page_b["next_cursor"]
    page_a = ca.get(
        f"{API}/audit-events", params={**PARAMS, "limit": 10, "cursor": page_b["next_cursor"]}
    ).json()
    assert all(r["trace_id"].startswith("ta-") for r in page_a["items"])


def test_the_audit_exported_row_belongs_to_the_caller_only(
    make_person: Callable[..., Person], owner_engine: Engine, app_engine: Engine
) -> None:
    a, b, ca, _ = two_admins(make_person)
    assert ca.get(f"{API}/audit-events/export.csv", params=PARAMS).status_code == 200
    assert len(exported_rows(owner_engine, a.tenant_id)) == 1
    assert exported_rows(owner_engine, b.tenant_id) == []
    assert "audit.exported" not in all_audit_text(owner_engine, b.tenant_id)
    with tenant_session(app_engine, b.tenant_id) as s:
        count = s.execute(
            text("select count(*) from audit_events where action = 'audit.exported'")
        ).scalar_one()
    assert count == 0


def test_tenant_b_does_not_see_tenant_a_export_row_in_its_own_file(
    make_person: Callable[..., Person],
) -> None:
    _, _, ca, cb = two_admins(make_person)
    ca.get(f"{API}/audit-events/export.csv", params=PARAMS)
    today = ist_today()
    wide = {"from": (today - timedelta(days=1)).isoformat(), "to": today.isoformat()}
    assert "audit_export" not in cb.get(f"{API}/audit-events/export.csv", params=wide).text


def test_the_app_role_still_cannot_update_or_delete_audit_rows(
    make_person: Callable[..., Person], owner_engine: Engine, app_engine: Engine
) -> None:
    a, _, ca, _ = two_admins(make_person)
    add_event(owner_engine, a.tenant_id, when=at(D))
    ca.get(f"{API}/audit-events/export.csv", params=PARAMS)
    for sql in ("update audit_events set result = 'x'", "delete from audit_events"):
        with pytest.raises(DBAPIError), tenant_session(app_engine, a.tenant_id) as s:
            s.execute(text(sql))  # the database must refuse: the table is append-only
