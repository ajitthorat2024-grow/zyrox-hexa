# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR D1 (.claude/reports/real-stubs-cheap-plan.md): `GET /connectors/catalog` and `GET /users`.

Spec: docs/03-api-contract.md rows `/connectors/catalog` (any signed-in user) and `/users` [A,S].
Interface assumed (plan D1-a, D1-b):
- Catalog: `{items: [CatalogEntry], next_cursor: null}`, entries `{type, group, name, description,
  status}`, status "available" only for what works today (google, postgres), else "soon".
- Users: permission `team:read` (admin, supervisor); agent, reviewer, ml_lead get 403; 401 signed
  out. Items are exactly `{id, name, email, role}`. Disabled users are hidden, active and invited
  shown. Order `lower(name), id`; `limit` default 50, clamped to 1..100; opaque cursor, a bad one
  is 400 `bad_cursor`. Read only: no audit rows are written.
Invented people and reserved domains only.
"""

import base64
from collections.abc import Callable, Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.customer_helpers import purge
from tests.integration.helpers import API, Person, sign_in_fully

USERS = f"{API}/users"
CATALOG = f"{API}/connectors/catalog"
USER_KEYS = {"id", "name", "email", "role"}
ENTRY_KEYS = {"type", "group", "name", "description", "status"}
SECRET_WORDS = ("password_hash", "mfa_secret", "google_sub", "mfa_enabled", "locked_until")


@pytest.fixture
def desk(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Person]:
    person = make_person(role="admin")
    try:
        yield person
    finally:
        purge(owner_engine, [person.tenant_id])


def signed_in(person: Person) -> TestClient:
    client = TestClient(app)
    sign_in_fully(client, person)
    return client


def add_user(
    owner: Engine, person: Person, name: str, *, status: str = "active", role: str = "agent"
) -> str:
    with owner.begin() as c:
        row = c.execute(
            text(
                "insert into users (tenant_id, email, name, role, status, password_hash,"
                " google_sub) values (:t, :e, :n, :r, :s, 'secret-hash-zqx', :g)"
                " returning id"
            ),
            {
                "t": person.tenant_id,
                "e": f"u-{uuid4().hex[:8]}@example.test",
                "n": name,
                "r": role,
                "s": status,
                "g": f"sub-zqx-{uuid4().hex[:8]}",
            },
        ).scalar_one()
    return str(row)


# ---- catalog -----------------------------------------------------------------------------------


def test_the_catalog_needs_a_sign_in() -> None:
    assert TestClient(app).get(CATALOG).status_code == 401


@pytest.mark.parametrize("role", ["admin", "supervisor", "agent", "reviewer", "ml_lead"])
def test_every_signed_in_role_can_read_the_catalog(
    make_person: Callable[..., Person], owner_engine: Engine, role: str
) -> None:
    person = make_person(role=role)
    try:
        out = signed_in(person).get(CATALOG)
    finally:
        purge(owner_engine, [person.tenant_id])
    assert out.status_code == 200, out.text
    assert out.json()["next_cursor"] is None
    assert out.json()["items"]


def test_catalog_entries_have_exactly_the_contract_keys(desk: Person) -> None:
    items = signed_in(desk).get(CATALOG).json()["items"]
    assert all(set(i) == ENTRY_KEYS for i in items)
    assert {i["status"] for i in items} <= {"available", "soon"}
    assert {i["group"] for i in items} == {"email", "chat", "customer_data", "alerts"}


def test_only_what_works_today_is_available(desk: Person) -> None:
    items = signed_in(desk).get(CATALOG).json()["items"]
    assert {i["type"] for i in items if i["status"] == "available"} == {"google", "postgres"}
    soon = {i["type"] for i in items if i["status"] == "soon"}
    assert {"mysql", "sqlserver", "rest", "csv", "slack", "whatsapp"} <= soon


def test_the_catalog_ignores_paging_and_is_the_same_every_time(desk: Person) -> None:
    client = signed_in(desk)
    first = client.get(CATALOG).json()
    again = client.get(CATALOG, params={"limit": 1, "cursor": "whatever"}).json()
    assert first == again


# ---- users: who may read -----------------------------------------------------------------------


def test_users_need_a_sign_in() -> None:
    assert TestClient(app).get(USERS).status_code == 401


@pytest.mark.parametrize("role", ["admin", "supervisor"])
def test_admin_and_supervisor_can_list_users(
    make_person: Callable[..., Person], owner_engine: Engine, role: str
) -> None:
    person = make_person(role=role)
    try:
        out = signed_in(person).get(USERS)
    finally:
        purge(owner_engine, [person.tenant_id])
    assert out.status_code == 200, out.text
    assert out.json()["items"]


@pytest.mark.parametrize("role", ["agent", "reviewer", "ml_lead"])
def test_other_roles_are_refused_with_403(
    make_person: Callable[..., Person], owner_engine: Engine, role: str
) -> None:
    person = make_person(role=role)
    try:
        out = signed_in(person).get(USERS)
    finally:
        purge(owner_engine, [person.tenant_id])
    assert out.status_code == 403
    assert "items" not in out.json()


# ---- users: what is returned -------------------------------------------------------------------


def test_each_user_has_exactly_id_name_email_role_and_no_secrets(
    owner_engine: Engine, desk: Person
) -> None:
    add_user(owner_engine, desk, "Bina Invented", role="supervisor")
    out = signed_in(desk).get(USERS)
    assert out.status_code == 200, out.text
    assert all(set(u) == USER_KEYS for u in out.json()["items"])
    for word in (*SECRET_WORDS, "secret-hash-zqx", "sub-zqx"):
        assert word not in out.text


def test_active_and_invited_users_are_shown_and_disabled_ones_are_hidden(
    owner_engine: Engine, desk: Person
) -> None:
    active = add_user(owner_engine, desk, "Active Invented")
    invited = add_user(owner_engine, desk, "Invited Invented", status="invited")
    disabled = add_user(owner_engine, desk, "Disabled Invented", status="disabled")
    shown = {u["id"] for u in signed_in(desk).get(USERS).json()["items"]}
    assert {active, invited} <= shown
    assert disabled not in shown


def test_the_signed_in_person_is_in_the_list_and_the_role_is_the_stored_one(
    owner_engine: Engine, desk: Person
) -> None:
    add_user(owner_engine, desk, "Ravi Invented", role="reviewer")
    items = signed_in(desk).get(USERS).json()["items"]
    assert {u["email"] for u in items} >= {desk.email}
    assert {u["role"] for u in items} <= {"admin", "supervisor", "agent", "reviewer", "ml_lead"}
    assert [u["role"] for u in items if u["name"] == "Ravi Invented"] == ["reviewer"]


def test_users_are_sorted_by_name_ignoring_case(owner_engine: Engine, desk: Person) -> None:
    for name in ("zed Invented", "Amar Invented", "bela Invented"):
        add_user(owner_engine, desk, name)
    names = [u["name"] for u in signed_in(desk).get(USERS).json()["items"]]
    assert names == sorted(names, key=str.lower)


def test_reading_users_writes_no_audit_rows_and_changes_nothing(
    owner_engine: Engine, desk: Person
) -> None:
    add_user(owner_engine, desk, "Quiet Invented")
    client = signed_in(desk)

    def snapshot() -> tuple[int, list[tuple[object, ...]]]:
        with owner_engine.connect() as c:
            audits = c.execute(
                text(
                    "select count(*) from audit_events where action not like 'auth.%'"
                    " and tenant_id = :t"
                ),
                {"t": desk.tenant_id},
            ).scalar_one()
            users = c.execute(
                text("select id, name, role, status from users where tenant_id = :t order by id"),
                {"t": desk.tenant_id},
            ).all()
        return audits, [tuple(r) for r in users]

    before = snapshot()
    client.get(USERS)
    client.get(USERS)
    assert snapshot() == before


# ---- users: paging -----------------------------------------------------------------------------


def test_pages_do_not_overlap_and_together_cover_everyone(
    owner_engine: Engine, desk: Person
) -> None:
    for n in range(7):
        add_user(owner_engine, desk, f"Person {n:02d} Invented")
    client = signed_in(desk)
    everyone = [u["id"] for u in client.get(USERS, params={"limit": 100}).json()["items"]]
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(10):
        params: dict[str, object] = {"limit": 3}
        if cursor:
            params["cursor"] = cursor
        body = client.get(USERS, params=params).json()
        assert len(body["items"]) <= 3
        seen += [u["id"] for u in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert cursor is None
    assert seen == everyone
    assert len(set(seen)) == len(seen) == 8


def test_users_with_the_same_name_page_without_loss_or_repeat(
    owner_engine: Engine, desk: Person
) -> None:
    for _ in range(5):
        add_user(owner_engine, desk, "Same Name")
    client = signed_in(desk)
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(10):
        params: dict[str, object] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        body = client.get(USERS, params=params).json()
        seen += [u["id"] for u in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == len(set(seen)) == 6


def test_the_last_page_has_no_next_cursor(desk: Person) -> None:
    body = signed_in(desk).get(USERS).json()
    assert body["next_cursor"] is None


def test_a_garbled_cursor_is_400_bad_cursor(desk: Person) -> None:
    out = signed_in(desk).get(USERS, params={"cursor": "not-a-cursor!!"})
    assert out.status_code == 400
    assert out.json()["code"] == "bad_cursor"


def test_a_cursor_with_a_nul_in_the_key_is_400_bad_cursor(desk: Person) -> None:
    raw = f"{uuid4()}|bad\x00key".encode()
    cursor = base64.urlsafe_b64encode(raw).decode()
    out = signed_in(desk).get(USERS, params={"cursor": cursor})
    assert out.status_code == 400
    assert out.json()["code"] == "bad_cursor"


def test_the_limit_is_kept_between_1_and_100(owner_engine: Engine, desk: Person) -> None:
    for n in range(3):
        add_user(owner_engine, desk, f"Lim {n} Invented")
    client = signed_in(desk)
    assert len(client.get(USERS, params={"limit": 0}).json()["items"]) == 1
    assert len(client.get(USERS, params={"limit": 100000}).json()["items"]) == 4


# ---- users: tenants ----------------------------------------------------------------------------


def test_a_tenant_a_admin_never_sees_tenant_b_users(
    make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    one, two = make_person(role="admin"), make_person(role="admin")
    try:
        mine = add_user(owner_engine, one, "Mine Invented")
        theirs = add_user(owner_engine, two, "Theirs Invented")
        seen_one = signed_in(one).get(USERS).json()["items"]
        seen_two = signed_in(two).get(USERS).json()["items"]
    finally:
        purge(owner_engine, [one.tenant_id, two.tenant_id])
    ids_one, ids_two = {u["id"] for u in seen_one}, {u["id"] for u in seen_two}
    assert mine in ids_one and theirs not in ids_one
    assert theirs in ids_two and mine not in ids_two
    assert two.email not in {u["email"] for u in seen_one}
    assert one.email not in {u["email"] for u in seen_two}
