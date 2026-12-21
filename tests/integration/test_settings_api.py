# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 2 (.claude/reports/remaining-work-plan.md): real settings/kill-switch and settings/data.

Spec: docs/03-api-contract.md, ADR-0032 section 3, decisions-log 20 Dec. Defaults taken where the
spec is silent (a later change of the decision shows up as a failing test):
- GET (both routes): any signed-in role (the page shows the state, read-only, to everyone);
  signed out is 401. PUT: admin only (`settings:manage`); every other role is 403 and changes and
  audits nothing.
- A tenant with no `tenant_settings` row reads the defaults: paused false, retention 90, cap 600.
- Kill switch PUT `{paused}` answers `{paused}`; it is stored in `tenant_settings.auto_reply_paused`
  with `updated_by` the actor; the next GET shows it at once.
- A real change writes exactly one `audit_events` row (actor user, a `settings.` action, old and
  new value in `detail`, a trace_id). Putting the value it already has changes nothing and writes
  no row (a flip needs a change).
- Data PUT `{retention_days 7..90, max_auto_replies_per_hour 0..2000}` (whole numbers); outside the
  range is 422 and changes nothing. `region` and `kms_key_alias` are read-only: a PUT that names
  them never changes them. A change writes one audit row with old and new values.
- No email, name or token in any response, audit detail or log line.
"""

import json
import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.helpers import API, Person, csrf, sign_in_fully

KILL = f"{API}/settings/kill-switch"
DATA = f"{API}/settings/data"
Make = Callable[..., tuple[Person, TestClient]]


@pytest.fixture
def desk(make_person: Callable[..., Person]) -> Make:
    def make(role: str = "admin") -> tuple[Person, TestClient]:
        person = make_person(role=role)
        client = TestClient(app)
        sign_in_fully(client, person)
        return person, client

    return make


def put(client: TestClient, path: str, body: dict[str, Any]) -> Any:
    return client.put(path, json=body, headers=csrf(client))


def data_body(retention: object = 90, cap: object = 600) -> dict[str, Any]:
    return {"retention_days": retention, "max_auto_replies_per_hour": cap}


def settings_events(owner: Engine, tenant: UUID, word: str) -> list[Any]:
    with owner.connect() as c:
        rows = c.execute(
            text(
                "select actor_kind, actor_user_id, action, result, detail, trace_id"
                " from audit_events where tenant_id = :t and action like 'settings.%' order by id"
            ),
            {"t": tenant},
        ).all()
    return [r for r in rows if word in r.action]


def stored(owner: Engine, tenant: UUID) -> Any:
    with owner.connect() as c:
        return c.execute(
            text(
                "select auto_reply_paused, retention_days, max_auto_replies_per_hour, updated_by"
                " from tenant_settings where tenant_id = :t"
            ),
            {"t": tenant},
        ).first()


def old_new(detail: dict[str, Any]) -> tuple[Any, Any]:
    old = [v for k, v in detail.items() if k.startswith(("old", "from", "before"))]
    new = [v for k, v in detail.items() if k.startswith(("new", "to", "after"))]
    assert old and new, f"detail must hold the old and the new value: {detail}"
    return old[0], new[0]


def user_id(owner: Engine, person: Person) -> UUID:
    with owner.connect() as c:
        return c.execute(  # type: ignore[no-any-return]
            text("select id from users where email = :e"), {"e": person.email}
        ).scalar_one()


# ---- kill switch: read ----------------------------------------------------------------


def test_a_new_tenant_reads_the_kill_switch_as_off(desk: Make) -> None:
    _, client = desk("admin")
    response = client.get(KILL)
    assert response.status_code == 200, response.text
    assert response.json() == {"paused": False}


@pytest.mark.parametrize("role", ["admin", "supervisor", "agent", "reviewer"])
def test_any_signed_in_role_can_read_the_kill_switch(desk: Make, role: str) -> None:
    _, client = desk(role)
    assert client.get(KILL).status_code == 200


def test_reading_the_kill_switch_needs_a_signed_in_person() -> None:
    assert TestClient(app).get(KILL).status_code == 401
    assert TestClient(app).put(KILL, json={"paused": True}).status_code == 401


# ---- kill switch: write ---------------------------------------------------------------


def test_an_admin_can_pause_and_the_next_read_shows_it(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    response = put(client, KILL, {"paused": True})
    assert response.status_code == 200, response.text
    assert response.json() == {"paused": True}
    assert client.get(KILL).json() == {"paused": True}
    row = stored(owner_engine, person.tenant_id)
    assert row.auto_reply_paused is True
    assert row.updated_by == user_id(owner_engine, person)


def test_an_admin_can_turn_auto_replies_back_on(desk: Make) -> None:
    _, client = desk("admin")
    assert put(client, KILL, {"paused": True}).status_code == 200
    assert put(client, KILL, {"paused": False}).json() == {"paused": False}
    assert client.get(KILL).json() == {"paused": False}


@pytest.mark.parametrize("role", ["supervisor", "agent", "reviewer", "ml_lead"])
def test_only_an_admin_can_flip_the_kill_switch(
    desk: Make, owner_engine: Engine, role: str
) -> None:
    person, client = desk(role)
    response = put(client, KILL, {"paused": True})
    assert response.status_code == 403
    assert client.get(KILL).json() == {"paused": False}
    assert settings_events(owner_engine, person.tenant_id, "kill") == []


@pytest.mark.parametrize("body", [{}, {"paused": "maybe"}, {"paused": None}, {"on": True}])
def test_a_bad_kill_switch_body_is_422_and_changes_nothing(
    desk: Make, owner_engine: Engine, body: dict[str, Any]
) -> None:
    person, client = desk("admin")
    assert put(client, KILL, body).status_code == 422
    assert client.get(KILL).json() == {"paused": False}
    assert settings_events(owner_engine, person.tenant_id, "kill") == []


def test_a_flip_writes_exactly_one_audit_row_with_actor_old_new_and_trace(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    assert put(client, KILL, {"paused": True}).status_code == 200
    (event,) = settings_events(owner_engine, person.tenant_id, "kill")
    assert event.actor_kind == "user"
    assert event.actor_user_id == user_id(owner_engine, person)
    assert event.result in {"ok", "success", "allowed", "done"}
    assert event.trace_id
    assert old_new(event.detail) == (False, True)


def test_turning_it_back_on_is_audited_as_a_second_row_with_the_values_swapped(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    put(client, KILL, {"paused": True})
    put(client, KILL, {"paused": False})
    first, second = settings_events(owner_engine, person.tenant_id, "kill")
    assert old_new(first.detail) == (False, True)
    assert old_new(second.detail) == (True, False)


def test_putting_the_same_value_again_changes_nothing_and_writes_no_extra_row(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    put(client, KILL, {"paused": True})
    again = put(client, KILL, {"paused": True})
    assert again.status_code == 200
    assert again.json() == {"paused": True}
    assert len(settings_events(owner_engine, person.tenant_id, "kill")) == 1


def test_a_kill_switch_audit_row_holds_no_email_name_or_token(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    response = put(client, KILL, {"paused": True})
    (event,) = settings_events(owner_engine, person.tenant_id, "kill")
    blob = json.dumps(event.detail) + response.text + (event.trace_id or "")
    assert person.email not in blob
    assert "Test Person" not in blob
    assert "@" not in blob
    assert "token" not in blob.lower() and "password" not in blob.lower()


def test_one_tenant_flipping_the_kill_switch_does_not_touch_another(desk: Make) -> None:
    _, admin_a = desk("admin")
    _, admin_b = desk("admin")
    put(admin_a, KILL, {"paused": True})
    assert admin_a.get(KILL).json() == {"paused": True}
    assert admin_b.get(KILL).json() == {"paused": False}


# ---- data settings: read --------------------------------------------------------------


def test_a_new_tenant_reads_the_default_data_settings(desk: Make) -> None:
    _, client = desk("admin")
    response = client.get(DATA)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"retention_days", "max_auto_replies_per_hour", "region", "kms_key_alias"}
    assert body["retention_days"] == 90
    assert body["max_auto_replies_per_hour"] == 600
    assert isinstance(body["region"], str) and body["region"]
    assert isinstance(body["kms_key_alias"], str) and body["kms_key_alias"]


@pytest.mark.parametrize("role", ["admin", "supervisor", "agent", "reviewer"])
def test_any_signed_in_role_can_read_the_data_settings(desk: Make, role: str) -> None:
    _, client = desk(role)
    assert client.get(DATA).status_code == 200


def test_the_numbers_are_whole_numbers_not_text_or_decimals(desk: Make) -> None:
    _, client = desk("admin")
    put(client, DATA, data_body(30, 100))
    body = client.get(DATA).json()
    for key in ("retention_days", "max_auto_replies_per_hour"):
        assert type(body[key]) is int


# ---- data settings: write -------------------------------------------------------------


def test_an_admin_saves_the_data_settings_and_the_next_read_shows_them(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    response = put(client, DATA, data_body(30, 250))
    assert response.status_code == 200, response.text
    assert response.json()["retention_days"] == 30
    assert response.json()["max_auto_replies_per_hour"] == 250
    after = client.get(DATA).json()
    assert (after["retention_days"], after["max_auto_replies_per_hour"]) == (30, 250)
    row = stored(owner_engine, person.tenant_id)
    assert (row.retention_days, row.max_auto_replies_per_hour) == (30, 250)
    assert row.updated_by == user_id(owner_engine, person)


@pytest.mark.parametrize(("retention", "cap"), [(7, 0), (90, 2000), (7, 2000), (90, 0)])
def test_the_edges_of_both_ranges_are_allowed(desk: Make, retention: int, cap: int) -> None:
    _, client = desk("admin")
    assert put(client, DATA, data_body(retention, cap)).status_code == 200


@pytest.mark.parametrize("retention", [-1, 0, 6, 91, 365])
def test_retention_outside_7_to_90_is_422_and_changes_nothing(
    desk: Make, owner_engine: Engine, retention: int
) -> None:
    person, client = desk("admin")
    assert put(client, DATA, data_body(retention, 600)).status_code == 422
    assert client.get(DATA).json()["retention_days"] == 90
    assert settings_events(owner_engine, person.tenant_id, "data") == []


@pytest.mark.parametrize("cap", [-1, 2001, 99_999])
def test_a_send_cap_outside_0_to_2000_is_422_and_changes_nothing(desk: Make, cap: int) -> None:
    _, client = desk("admin")
    assert put(client, DATA, data_body(90, cap)).status_code == 422
    assert client.get(DATA).json()["max_auto_replies_per_hour"] == 600


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"retention_days": 30},
        {"max_auto_replies_per_hour": 10},
        data_body("thirty", 10),
        data_body(30, "ten"),
        data_body(30.5, 10),
        data_body(30, 10.5),
        data_body(None, 10),
    ],
)
def test_a_bad_data_body_is_422_never_a_server_error(desk: Make, body: dict[str, Any]) -> None:
    _, client = desk("admin")
    assert put(client, DATA, body).status_code == 422


@pytest.mark.parametrize("role", ["supervisor", "agent", "reviewer", "ml_lead"])
def test_only_an_admin_can_change_the_data_settings(
    desk: Make, owner_engine: Engine, role: str
) -> None:
    person, client = desk(role)
    assert put(client, DATA, data_body(30, 10)).status_code == 403
    assert client.get(DATA).json()["retention_days"] == 90
    assert settings_events(owner_engine, person.tenant_id, "data") == []


def test_data_changes_need_a_signed_in_person() -> None:
    assert TestClient(app).put(DATA, json=data_body()).status_code == 401


def test_region_and_key_alias_cannot_be_changed_through_the_api(desk: Make) -> None:
    _, client = desk("admin")
    before = client.get(DATA).json()
    response = put(
        client,
        DATA,
        {**data_body(30, 10), "region": "us-east-1", "kms_key_alias": "alias/other"},
    )
    assert response.status_code in {200, 422}
    after = client.get(DATA).json()
    assert after["region"] == before["region"]
    assert after["kms_key_alias"] == before["kms_key_alias"]


def test_a_data_change_writes_exactly_one_audit_row_with_old_and_new_values(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    assert put(client, DATA, data_body(30, 250)).status_code == 200
    (event,) = settings_events(owner_engine, person.tenant_id, "data")
    assert event.actor_kind == "user"
    assert event.actor_user_id == user_id(owner_engine, person)
    assert event.trace_id
    blob = json.dumps(event.detail)
    for value in ("90", "30", "600", "250"):
        assert value in blob, f"{value} missing from {blob}"
    assert person.email not in blob and "@" not in blob


def test_saving_the_same_data_settings_again_writes_no_extra_row(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    put(client, DATA, data_body(30, 250))
    assert put(client, DATA, data_body(30, 250)).status_code == 200
    assert len(settings_events(owner_engine, person.tenant_id, "data")) == 1


def test_changing_the_data_settings_does_not_touch_the_kill_switch(desk: Make) -> None:
    _, client = desk("admin")
    put(client, KILL, {"paused": True})
    put(client, DATA, data_body(30, 250))
    assert client.get(KILL).json() == {"paused": True}
    put(client, KILL, {"paused": False})
    after = client.get(DATA).json()
    assert (after["retention_days"], after["max_auto_replies_per_hour"]) == (30, 250)


def test_one_tenants_data_settings_never_show_in_another(desk: Make) -> None:
    _, admin_a = desk("admin")
    _, admin_b = desk("admin")
    put(admin_a, DATA, data_body(7, 5))
    seen = admin_b.get(DATA).json()
    assert (seen["retention_days"], seen["max_auto_replies_per_hour"]) == (90, 600)


def test_settings_changes_leave_no_personal_data_in_the_logs(
    desk: Make, caplog: pytest.LogCaptureFixture
) -> None:
    person, client = desk("admin")
    with caplog.at_level(logging.DEBUG):
        put(client, KILL, {"paused": True})
        put(client, DATA, data_body(30, 250))
    assert person.email not in caplog.text
    assert "Test Person" not in caplog.text
