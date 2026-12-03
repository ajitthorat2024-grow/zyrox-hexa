"""Sign-in against the real database: password, authenticator code, session, CSRF, audit trail."""

import time
from collections.abc import Callable
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.helpers import (
    API,
    PASSWORD,
    Person,
    code,
    csrf,
    events,
    login,
    sign_in_fully,
)
from zyrox.auth import totp
from zyrox.auth.seed import seed_admin


def test_full_sign_in_with_a_code_gives_a_session_and_me(
    client: TestClient, make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    person = make_person()
    response = client.post(
        f"{API}/auth/login", json={"email": person.email.upper(), "password": PASSWORD}
    )
    assert response.status_code == 200
    assert response.json() == {"mfa_required": True, "enrollment_required": False}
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
    assert response.json() == {"mfa_required": False, "enrollment_required": False}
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
        assert person_login.json() == {"mfa_required": True, "enrollment_required": False}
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
