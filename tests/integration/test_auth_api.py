"""Sign-in against the real database: password, authenticator code, session, CSRF, audit trail."""

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.deps import get_engine
from apps.api.main import app
from zyrox.auth import passwords, tokens, totp
from zyrox.auth.seed import seed_admin

PASSWORD = "a-long-test-password"  # noqa: S105
API = "/api/v1"


@dataclass(frozen=True)
class Person:
    email: str
    password: str
    secret: str
    tenant_id: UUID


@pytest.fixture
def client(app_engine: Engine) -> Iterator[TestClient]:
    app.dependency_overrides[get_engine] = lambda: app_engine
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def make_person(owner_engine: Engine) -> Iterator[Callable[..., Person]]:
    """Create sign-in users in their own tenants, and remove everything afterwards."""
    tenants: list[UUID] = []

    def make(*, mfa: bool = True, status: str = "active") -> Person:
        email = f"p-{uuid4().hex[:10]}@example.test"
        secret = totp.new_secret()
        with owner_engine.begin() as connection:
            tenant = connection.execute(
                text("insert into tenants (name) values ('Test Co') returning id")
            ).scalar_one()
            tenants.append(tenant)
            connection.execute(
                text(
                    "insert into users (tenant_id, email, name, role, status, password_hash,"
                    " mfa_secret_enc, mfa_enabled) values (:t, :e, 'Test Person', 'supervisor',"
                    " :s, :p, :m, :f)"
                ),
                {
                    "t": tenant,
                    "e": email,
                    "s": status,
                    "p": passwords.hash_password(PASSWORD),
                    "m": tokens.encrypt_secret(secret),
                    "f": mfa,
                },
            )
        return Person(email, PASSWORD, secret, tenant)

    yield make
    with owner_engine.begin() as connection:
        for tenant in tenants:
            for table in ("audit_events", "user_sessions", "tenant_settings", "users"):
                connection.execute(
                    text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                    {"t": tenant},
                )
            connection.execute(text("delete from tenants where id = :t"), {"t": tenant})


def events(owner_engine: Engine, tenant_id: UUID) -> list[tuple[str, str]]:
    with owner_engine.connect() as connection:
        rows = connection.execute(
            text("select action, result from audit_events where tenant_id = :t order by id"),
            {"t": tenant_id},
        )
        return [(row.action, row.result) for row in rows]


def code(person: Person, seconds_ahead: int = 0) -> str:
    return totp.code_at(person.secret, time.time() + seconds_ahead)


def login(client: TestClient, person: Person, password: str | None = None) -> int:
    body = {"email": person.email, "password": password or person.password, "remember": False}
    status: int = client.post(f"{API}/auth/login", json=body).status_code
    return status


def csrf(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


def sign_in_fully(client: TestClient, person: Person, seconds_ahead: int = 0) -> None:
    assert login(client, person) == 200
    response = client.post(
        f"{API}/auth/mfa/verify", json={"code": code(person, seconds_ahead)}, headers=csrf(client)
    )
    assert response.status_code == 200, response.text


def test_full_sign_in_with_a_code_gives_a_session_and_me(
    client: TestClient, make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    person = make_person()
    response = client.post(
        f"{API}/auth/login", json={"email": person.email.upper(), "password": PASSWORD}
    )
    assert response.status_code == 200
    assert response.json() == {"mfa_required": True}
    assert client.get(f"{API}/me").status_code == 401  # the password alone is not enough

    verified = client.post(
        f"{API}/auth/mfa/verify", json={"code": code(person)}, headers=csrf(client)
    )
    assert verified.status_code == 200
    me = client.get(f"{API}/me").json()
    assert me["user"]["email"] == person.email
    assert me["user"]["role"] == "supervisor"
    assert me["tenant"]["id"] == str(person.tenant_id)
    assert "approvals:assign" in me["permissions"]
    assert verified.json() == me
    assert events(owner_engine, person.tenant_id) == [
        ("auth.password", "ok"),
        ("auth.mfa", "ok"),
        ("auth.login", "ok"),
    ]


def test_cookies_are_locked_down(client: TestClient, make_person: Callable[..., Person]) -> None:
    person = make_person()
    response = client.post(f"{API}/auth/login", json={"email": person.email, "password": PASSWORD})
    cookies = {h.split("=")[0]: h.lower() for h in response.headers.get_list("set-cookie")}
    assert "httponly" in cookies["zyrox_session"] and "samesite=lax" in cookies["zyrox_session"]
    assert "httponly" not in cookies["csrf_token"]  # the dashboard has to read this one


def test_the_session_changes_after_the_code_is_accepted(
    client: TestClient, make_person: Callable[..., Person]
) -> None:
    person = make_person()
    login(client, person)
    before = client.cookies.get("zyrox_session")
    client.post(f"{API}/auth/mfa/verify", json={"code": code(person)}, headers=csrf(client))
    assert client.cookies.get("zyrox_session") not in (None, before)


def test_wrong_password_and_unknown_email_look_the_same(
    client: TestClient, make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    person = make_person()
    wrong = client.post(
        f"{API}/auth/login", json={"email": person.email, "password": "nope-nope-nope"}
    )
    unknown = client.post(
        f"{API}/auth/login", json={"email": "who@example.test", "password": "nope-nope-nope"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.json()["code"] == "bad_credentials"
    assert events(owner_engine, person.tenant_id) == [("auth.password", "failed")]


def test_five_wrong_passwords_lock_the_account_even_for_the_right_one(
    client: TestClient, make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    person = make_person()
    statuses = [login(client, person, "wrong-wrong-wrong") for _ in range(5)]
    assert statuses == [401, 401, 401, 401, 423]
    assert login(client, person) == 423
    assert events(owner_engine, person.tenant_id)[-2:] == [
        ("auth.password", "locked"),
        ("auth.password", "locked"),
    ]


def test_a_wrong_or_replayed_code_is_refused(
    client: TestClient, make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    person = make_person()
    login(client, person)
    bad = client.post(f"{API}/auth/mfa/verify", json={"code": "000000"}, headers=csrf(client))
    assert (bad.status_code, bad.json()["code"]) == (401, "bad_code")
    good = code(person)
    assert (
        client.post(f"{API}/auth/mfa/verify", json={"code": good}, headers=csrf(client)).status_code
        == 200
    )

    other = TestClient(app)  # a second sign-in tries the code that was just used
    login(other, person)
    again = other.post(f"{API}/auth/mfa/verify", json={"code": good}, headers=csrf(other))
    assert again.status_code == 401
    assert ("auth.mfa", "failed") in events(owner_engine, person.tenant_id)


def test_changes_need_the_csrf_header(
    client: TestClient, make_person: Callable[..., Person]
) -> None:
    person = make_person()
    sign_in_fully(client, person)
    refused = client.post(f"{API}/auth/logout")
    assert (refused.status_code, refused.json()["code"]) == (403, "csrf")
    assert client.get(f"{API}/me").status_code == 200  # and the session is still alive
    assert client.post(f"{API}/auth/logout", headers={"X-CSRF-Token": "forged"}).status_code == 403


def test_logout_ends_the_session_for_good(
    client: TestClient, make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    person = make_person()
    sign_in_fully(client, person)
    stolen = client.cookies.get("zyrox_session")
    assert client.post(f"{API}/auth/logout", headers=csrf(client)).status_code == 204
    assert client.get(f"{API}/me").status_code == 401
    replay = TestClient(app, cookies={"zyrox_session": stolen or ""})
    assert replay.get(f"{API}/me").status_code == 401
    assert events(owner_engine, person.tenant_id)[-1] == ("auth.logout", "ok")


def test_a_session_does_not_work_under_another_tenants_id(
    client: TestClient, make_person: Callable[..., Person]
) -> None:
    mine, other = make_person(), make_person()
    sign_in_fully(client, mine)
    token = (client.cookies.get("zyrox_session") or "").partition(".")[2]
    forged = TestClient(app, cookies={"zyrox_session": f"{other.tenant_id}.{token}"})
    assert forged.get(f"{API}/me").status_code == 401
    assert TestClient(app, cookies={"zyrox_session": "garbage"}).get(f"{API}/me").status_code == 401
    assert TestClient(app).get(f"{API}/me").status_code == 401


def test_forgot_password_answers_the_same_for_everyone(
    client: TestClient, make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    person = make_person()
    known = client.post(f"{API}/auth/password/forgot", json={"email": person.email})
    unknown = client.post(f"{API}/auth/password/forgot", json={"email": "who@example.test"})
    assert known.status_code == unknown.status_code == 202
    assert known.content == unknown.content
    assert events(owner_engine, person.tenant_id) == [("auth.password_reset_requested", "accepted")]


def test_someone_without_an_authenticator_signs_in_with_the_password_only(
    client: TestClient, make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    person = make_person(mfa=False)
    response = client.post(f"{API}/auth/login", json={"email": person.email, "password": PASSWORD})
    assert response.json() == {"mfa_required": False}
    assert client.get(f"{API}/me").status_code == 200
    assert events(owner_engine, person.tenant_id)[-1] == ("auth.login", "ok")


def test_a_disabled_user_cannot_sign_in(
    client: TestClient, make_person: Callable[..., Person]
) -> None:
    person = make_person(status="disabled")
    assert login(client, person) == 401


def test_the_seeded_admin_can_sign_in_with_the_printed_secret(
    client: TestClient, owner_engine: Engine
) -> None:
    email = f"admin-{uuid4().hex[:8]}@example.test"
    result = seed_admin(owner_engine, email, f"Seed Co {uuid4().hex[:6]}")
    assert result.created and result.password and result.totp_secret
    assert not seed_admin(owner_engine, email, "Seed Co").created  # a second run changes nothing
    try:
        person_login = client.post(
            f"{API}/auth/login", json={"email": email, "password": result.password}
        )
        assert person_login.json() == {"mfa_required": True}
        verified = client.post(
            f"{API}/auth/mfa/verify",
            json={"code": totp.code_at(result.totp_secret, time.time())},
            headers=csrf(client),
        )
        assert verified.status_code == 200
        assert verified.json()["user"]["role"] == "admin"
    finally:
        with owner_engine.begin() as connection:
            tenant = connection.execute(
                text("select tenant_id from users where email = :e"), {"e": email}
            ).scalar_one()
            for table in ("audit_events", "user_sessions", "tenant_settings", "users"):
                connection.execute(
                    text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                    {"t": tenant},
                )
            connection.execute(text("delete from tenants where id = :t"), {"t": tenant})
