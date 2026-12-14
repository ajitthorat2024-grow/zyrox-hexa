"""Admins must set up an authenticator app before they can sign in."""

import time
from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.integration.helpers import API, PASSWORD, Person, csrf, events, login
from zyrox.auth import totp


def start(client: TestClient) -> dict[str, str]:
    response = client.post(f"{API}/auth/mfa/enroll/start", headers=csrf(client))
    assert response.status_code == 200, response.text
    body: dict[str, str] = response.json()
    return body


def confirm(client: TestClient, secret: str, seconds_ahead: int = 0) -> int:
    code = totp.code_at(secret, time.time() + seconds_ahead)
    status: int = client.post(
        f"{API}/auth/mfa/enroll/confirm", json={"code": code}, headers=csrf(client)
    ).status_code
    return status


def test_an_admin_without_an_authenticator_must_enroll_before_getting_a_session(
    client: TestClient, make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    admin = make_person(mfa=False, role="admin")
    response = client.post(f"{API}/auth/login", json={"email": admin.email, "password": PASSWORD})
    assert response.json() == {"mfa_required": True, "enrollment_required": True}
    assert client.get(f"{API}/me").status_code == 401

    # The ordinary code step refuses someone who has nothing enrolled yet.
    refused = client.post(f"{API}/auth/mfa/verify", json={"code": "123456"}, headers=csrf(client))
    assert (refused.status_code, refused.json()["code"]) == (409, "enrollment_required")

    offered = start(client)
    assert offered["uri"].startswith("otpauth://totp/MailDesk%20AI%3A")
    assert offered["qr_data_uri"].startswith("data:image/svg+xml")
    assert len(offered["secret"]) == 32

    wrong = client.post(
        f"{API}/auth/mfa/enroll/confirm", json={"code": "000000"}, headers=csrf(client)
    )
    assert (wrong.status_code, wrong.json()["code"]) == (401, "bad_code")
    assert client.get(f"{API}/me").status_code == 401

    assert confirm(client, offered["secret"]) == 200
    me = client.get(f"{API}/me").json()
    assert me["user"]["role"] == "admin"
    assert events(owner_engine, admin.tenant_id) == [
        ("auth.password", "ok"),
        ("auth.mfa_enroll_started", "ok"),
        ("auth.mfa_enrolled", "failed"),
        ("auth.mfa_enrolled", "ok"),
        ("auth.login", "ok"),
    ]


def test_after_enrolling_the_next_sign_in_asks_for_a_code_not_for_enrollment(
    client: TestClient, make_person: Callable[..., Person]
) -> None:
    admin = make_person(mfa=False, role="admin")
    login(client, admin)
    secret = start(client)["secret"]
    assert confirm(client, secret) == 200
    assert client.post(f"{API}/auth/logout", headers=csrf(client)).status_code == 204

    again = client.post(f"{API}/auth/login", json={"email": admin.email, "password": PASSWORD})
    assert again.json() == {"mfa_required": True, "enrollment_required": False}
    code = totp.code_at(secret, time.time() + 30)  # the first code's step is already used
    ok = client.post(f"{API}/auth/mfa/verify", json={"code": code}, headers=csrf(client))
    assert ok.status_code == 200


def test_starting_again_replaces_the_secret(
    client: TestClient, make_person: Callable[..., Person]
) -> None:
    admin = make_person(mfa=False, role="admin")
    login(client, admin)
    first, second = start(client)["secret"], start(client)["secret"]
    assert first != second
    assert confirm(client, first) == 401
    assert confirm(client, second) == 200


def test_the_enrollment_steps_need_a_pending_session_and_the_csrf_header(
    client: TestClient, make_person: Callable[..., Person]
) -> None:
    assert client.post(f"{API}/auth/mfa/enroll/start").status_code == 401
    admin = make_person(mfa=False, role="admin")
    login(client, admin)
    assert client.post(f"{API}/auth/mfa/enroll/start").status_code == 403  # no CSRF header
    assert client.post(f"{API}/auth/mfa/enroll/confirm", json={"code": "123456"}).status_code == 403
    confirm_first = client.post(
        f"{API}/auth/mfa/enroll/confirm", json={"code": "123456"}, headers=csrf(client)
    )
    assert (confirm_first.status_code, confirm_first.json()["code"]) == (
        409,
        "enrollment_not_started",
    )


def test_someone_already_enrolled_cannot_enroll_again(
    client: TestClient, make_person: Callable[..., Person]
) -> None:
    admin = make_person(mfa=True, role="admin")  # signing in leaves a pending session
    login(client, admin)
    refused = client.post(f"{API}/auth/mfa/enroll/start", headers=csrf(client))
    assert (refused.status_code, refused.json()["code"]) == (409, "already_enrolled")


def test_wrong_codes_during_enrollment_lock_the_account(
    client: TestClient, make_person: Callable[..., Person]
) -> None:
    admin = make_person(mfa=False, role="admin")
    login(client, admin)
    start(client)
    statuses = [
        client.post(
            f"{API}/auth/mfa/enroll/confirm", json={"code": "000000"}, headers=csrf(client)
        ).status_code
        for _ in range(5)
    ]
    assert statuses == [401, 401, 401, 401, 423]


def test_only_admins_are_forced_to_enroll(
    client: TestClient, make_person: Callable[..., Person]
) -> None:
    for role in ("supervisor", "agent", "reviewer"):
        person = make_person(mfa=False, role=role)
        body = TestClient(client.app).post(
            f"{API}/auth/login", json={"email": person.email, "password": PASSWORD}
        )
        assert body.json() == {"mfa_required": False, "enrollment_required": False}, role
