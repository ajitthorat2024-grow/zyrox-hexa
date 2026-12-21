# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 3a (.claude/reports/plan-pr3-users-admin.md): invite, change role and remove a person.

Spec: docs/03-api-contract.md (POST /users/invite, PATCH /users/{id}, DELETE /users/{id}: admin
only), docs/01-product-spec.md (team and roles), decisions-log ("no email invite in V1, the link is
shown to the admin"). Defaults taken where the spec is silent (a later change of a decision shows
up as a failing test):
- New permission `team:manage`, admin only. Others 403, signed out 401, missing CSRF 403.
- Invite answers 201 `{user, invite_link, expires_at}` with `Cache-Control: no-store`; the link ends
  in `/accept-invite?token=<token>`; the token lives 7 days; only its sha256 is stored.
- Duplicate email (same tenant, other tenant, other case) is the same generic 409 `email_taken`.
- A role outside the enum is 422. Re-inviting a disabled person re-uses the row (status invited).
- PATCH with the same role changes and audits nothing (200). Unknown or other-tenant id is 404.
- Last active admin cannot be demoted or removed (409 `last_admin`); self change is 409
  `cannot_change_self`.
- DELETE is soft: status disabled, hidden from the list, sessions revoked, access lost at once.
- One audit row per change (`users.invite`, `users.role_change`, `users.remove`), roles only, never
  a name, email or token; a fresh uuid4 hex trace id.
"""

import json
import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.helpers import API, PASSWORD, Person, csrf, sign_in_fully
from zyrox.auth import passwords, tokens, totp
from zyrox.auth.errors import AuthError
from zyrox.common.db import tenant_session

INVITE = f"{API}/users/invite"
USERS = f"{API}/users"
Make = Callable[..., tuple[Person, TestClient]]
NAME = "Invented Newcomer"


@pytest.fixture
def desk(make_person: Callable[..., Person]) -> Make:
    def make(role: str = "admin") -> tuple[Person, TestClient]:
        person = make_person(role=role)
        client = TestClient(app)
        sign_in_fully(client, person)
        return person, client

    return make


def invite(client: TestClient, email: str | None = None, **over: Any) -> Any:
    body = {"name": NAME, "email": email or f"new-{uuid4().hex[:8]}@example.test", "role": "agent"}
    return client.post(INVITE, json={**body, **over}, headers=csrf(client))


def invite_raw(client: TestClient, **over: Any) -> Any:
    """Send exactly these fields over a valid body (an empty or null email reaches the server)."""
    body = {"name": NAME, "email": f"new-{uuid4().hex[:8]}@example.test", "role": "agent"}
    return client.post(INVITE, json={**body, **over}, headers=csrf(client))


def patch(client: TestClient, user_id: object, role: str) -> Any:
    return client.patch(f"{USERS}/{user_id}", json={"role": role}, headers=csrf(client))


def delete(client: TestClient, user_id: object) -> Any:
    return client.delete(f"{USERS}/{user_id}", headers=csrf(client))


def add_colleague(
    owner: Engine, tenant: UUID, role: str = "agent", status: str = "active"
) -> Person:
    """Another sign-in-able person in an existing tenant (cleaned up with the tenant)."""
    email = f"c-{uuid4().hex[:10]}@example.test"
    secret = totp.new_secret()
    with owner.begin() as c:
        c.execute(
            text(
                "insert into users (tenant_id, email, name, role, status, password_hash,"
                " mfa_secret_enc, mfa_enabled) values (:t, :e, 'Colleague Person', :r, :s, :p,"
                " :m, true)"
            ),
            {
                "t": tenant,
                "e": email,
                "r": role,
                "s": status,
                "p": passwords.hash_password(PASSWORD),
                "m": tokens.encrypt_secret(secret),
            },
        )
    return Person(email, PASSWORD, secret, tenant)


def uid(owner: Engine, email: str) -> UUID:
    with owner.connect() as c:
        return c.execute(  # type: ignore[no-any-return]
            text("select id from users where lower(email) = lower(:e)"), {"e": email}
        ).scalar_one()


def row(owner: Engine, user: UUID) -> Any:
    with owner.connect() as c:
        return c.execute(
            text(
                "select tenant_id, name, email, role, status, invite_token_hash,"
                " invite_expires_at from users where id = :u"
            ),
            {"u": user},
        ).one()


def token_of(response: Any) -> str:
    link = response.json()["invite_link"]
    return str(parse_qs(urlparse(link).query)["token"][0])


def audit(owner: Engine, tenant: UUID, prefix: str = "users.") -> list[Any]:
    with owner.connect() as c:
        return list(
            c.execute(
                text(
                    "select actor_kind, actor_user_id, action, result, subject_type, subject_id,"
                    " detail, trace_id, tenant_id from audit_events where tenant_id = :t"
                    " and action like :p order by id"
                ),
                {"t": tenant, "p": prefix + "%"},
            )
        )


def listed_ids(client: TestClient) -> set[str]:
    response = client.get(f"{USERS}?limit=100")
    assert response.status_code == 200, response.text
    return {u["id"] for u in response.json()["items"]}


# ---- permissions ----------------------------------------------------------------------


@pytest.mark.parametrize("role", ["supervisor", "agent", "reviewer", "ml_lead"])
def test_only_an_admin_can_invite_change_or_remove(
    desk: Make, owner_engine: Engine, role: str
) -> None:
    person, client = desk(role)
    target = add_colleague(owner_engine, person.tenant_id)
    target_id = uid(owner_engine, target.email)
    assert invite(client).status_code == 403
    assert patch(client, target_id, "reviewer").status_code == 403
    assert delete(client, target_id).status_code == 403
    after = row(owner_engine, target_id)
    assert (after.role, after.status) == ("agent", "active")
    assert audit(owner_engine, person.tenant_id) == []


def test_signed_out_callers_get_401_on_all_three() -> None:
    client = TestClient(app)
    some = uuid4()
    body = {"name": "x", "email": "a@example.test", "role": "agent"}
    assert client.post(INVITE, json=body).status_code == 401
    assert client.post(INVITE, json={}).status_code == 401
    assert client.patch(f"{USERS}/{some}", json={"role": "agent"}).status_code == 401
    assert client.delete(f"{USERS}/{some}").status_code == 401


def test_all_three_need_the_csrf_header(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    target = uid(owner_engine, add_colleague(owner_engine, person.tenant_id).email)
    body = {"name": NAME, "email": "nocsrf@example.test", "role": "agent"}
    assert client.post(INVITE, json=body).status_code == 403
    assert client.patch(f"{USERS}/{target}", json={"role": "reviewer"}).status_code == 403
    assert client.delete(f"{USERS}/{target}").status_code == 403
    assert row(owner_engine, target).status == "active"
    assert audit(owner_engine, person.tenant_id) == []


# ---- invite ---------------------------------------------------------------------------


def test_an_admin_invites_and_gets_a_link_that_expires_in_seven_days(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    email = f"new-{uuid4().hex[:8]}@example.test"
    response = invite(client, email, role="reviewer")
    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"user", "invite_link", "expires_at"}
    assert body["user"]["role"] == "reviewer" and body["user"]["email"] == email
    assert body["user"]["name"] == NAME
    link = urlparse(body["invite_link"])
    assert link.path.endswith("/accept-invite") and parse_qs(link.query)["token"][0]
    expires = datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00"))
    ahead = expires - datetime.now(UTC)
    assert timedelta(days=6, hours=23) < ahead <= timedelta(days=7, minutes=1)
    assert response.headers["cache-control"] == "no-store"
    stored = row(owner_engine, UUID(body["user"]["id"]))
    assert stored.status == "invited" and stored.tenant_id == person.tenant_id


def test_an_invited_person_shows_in_the_list_with_the_role(desk: Make) -> None:
    _, client = desk("admin")
    made = invite(client, role="supervisor").json()["user"]
    listed = {u["id"]: u for u in client.get(f"{USERS}?limit=100").json()["items"]}
    assert listed[made["id"]]["role"] == "supervisor"


def test_only_the_hash_of_the_token_is_stored(
    desk: Make, owner_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    person, client = desk("admin")
    with caplog.at_level(logging.DEBUG):
        response = invite(client)
    token = token_of(response)
    assert len(token) >= 32
    stored = row(owner_engine, UUID(response.json()["user"]["id"]))
    assert stored.invite_token_hash == tokens.hash_token(token)
    assert token not in caplog.text
    with owner_engine.connect() as c:
        for table in ("users", "audit_events", "user_sessions"):
            dump = c.execute(text(f"select t::text from {table} t")).scalars().all()  # noqa: S608
            hits = [d for d in dump if token in d]
            assert hits == [], f"raw token found in {table}"
    assert token not in json.dumps(audit(owner_engine, person.tenant_id)[0].detail)


def test_two_invites_get_different_tokens(desk: Make) -> None:
    _, client = desk("admin")
    assert token_of(invite(client)) != token_of(invite(client))


@pytest.mark.parametrize("role", ["owner", "superuser", "", "ADMIN ", None])
def test_a_role_outside_the_list_is_422_and_creates_nobody(
    desk: Make, owner_engine: Engine, role: object
) -> None:
    person, client = desk("admin")
    assert invite(client, role=role).status_code == 422
    with owner_engine.connect() as c:
        n = c.execute(
            text("select count(*) from users where tenant_id = :t"), {"t": person.tenant_id}
        ).scalar_one()
    assert n == 1  # only the admin


@pytest.mark.parametrize(
    "over",
    [
        {"name": ""},
        {"name": "x" * 101},
        {"name": None},
        {"email": "not-an-email"},
        {"email": ""},
        {"email": None},
    ],
)
def test_a_bad_name_or_email_is_422(desk: Make, over: dict[str, Any]) -> None:
    _, client = desk("admin")
    assert invite_raw(client, **over).status_code == 422


def test_a_missing_field_is_422(desk: Make) -> None:
    _, client = desk("admin")
    assert (
        client.post(INVITE, json={"email": "a@example.test"}, headers=csrf(client)).status_code
        == 422
    )


def test_inviting_an_existing_email_in_the_same_tenant_is_a_generic_409(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    response = invite(client, person.email)
    assert response.status_code == 409
    assert response.json()["code"] == "email_taken"
    again = invite(client, person.email.upper())
    assert (again.status_code, again.json()["code"]) == (409, "email_taken")


def test_an_email_that_is_already_invited_is_taken(desk: Make) -> None:
    _, client = desk("admin")
    email = f"twice-{uuid4().hex[:6]}@example.test"
    assert invite(client, email).status_code == 201
    assert invite(client, email).json()["code"] == "email_taken"


def test_an_email_in_another_tenant_gives_the_same_409_without_revealing_it(desk: Make) -> None:
    _, admin_a = desk("admin")
    other, _ = desk("agent")
    own = invite(admin_a, other.email)
    mixed_case = invite(admin_a, other.email.upper())
    free = invite(admin_a, f"free-{uuid4().hex[:6]}@example.test")
    assert free.status_code == 201
    for response in (own, mixed_case):
        assert response.status_code == 409
        assert response.json()["code"] == "email_taken"
        assert "tenant" not in response.text.lower() and other.email not in response.text


def test_re_inviting_a_removed_person_reuses_the_row_with_a_new_token(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    first = invite(client, role="agent")
    user_id = UUID(first.json()["user"]["id"])
    email = first.json()["user"]["email"]
    old_hash = row(owner_engine, user_id).invite_token_hash
    assert delete(client, user_id).status_code == 204
    second = invite(client, email, role="reviewer", name="Another Invented")
    assert second.status_code == 201, second.text
    assert second.json()["user"]["id"] == str(user_id)
    after = row(owner_engine, user_id)
    assert (after.status, after.role) == ("invited", "reviewer")
    assert after.invite_token_hash not in (None, old_hash)
    assert after.invite_token_hash == tokens.hash_token(token_of(second))
    assert tokens.hash_token(token_of(first)) != after.invite_token_hash
    assert user_id in {UUID(i) for i in listed_ids(client)}
    assert person.tenant_id == after.tenant_id


# ---- change role ----------------------------------------------------------------------


def test_an_admin_changes_a_role(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    target = uid(owner_engine, add_colleague(owner_engine, person.tenant_id).email)
    response = patch(client, target, "supervisor")
    assert response.status_code == 200, response.text
    assert response.json()["role"] == "supervisor" and response.json()["id"] == str(target)
    assert row(owner_engine, target).role == "supervisor"
    assert {u["id"]: u["role"] for u in client.get(f"{USERS}?limit=100").json()["items"]}[
        str(target)
    ] == "supervisor"


def test_a_new_role_takes_effect_on_the_next_request(desk: Make, owner_engine: Engine) -> None:
    person, admin = desk("admin")
    colleague = add_colleague(owner_engine, person.tenant_id, role="agent")
    other = TestClient(app)
    sign_in_fully(other, colleague)
    assert other.get(USERS).status_code == 403
    assert patch(admin, uid(owner_engine, colleague.email), "supervisor").status_code == 200
    assert other.get(USERS).status_code == 200


def test_changing_to_the_same_role_is_200_and_writes_no_audit_row(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    target = uid(owner_engine, add_colleague(owner_engine, person.tenant_id).email)
    assert patch(client, target, "agent").status_code == 200
    assert audit(owner_engine, person.tenant_id) == []


def test_a_role_outside_the_list_on_patch_is_422(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    target = uid(owner_engine, add_colleague(owner_engine, person.tenant_id).email)
    assert patch(client, target, "owner").status_code == 422
    assert client.patch(f"{USERS}/{target}", json={}, headers=csrf(client)).status_code == 422
    assert row(owner_engine, target).role == "agent"


def test_an_unknown_id_is_404_on_patch_and_delete(desk: Make) -> None:
    _, client = desk("admin")
    assert patch(client, uuid4(), "agent").status_code == 404
    assert patch(client, uuid4(), "agent").json()["code"] == "not_found"
    assert delete(client, uuid4()).status_code == 404


def test_a_person_of_another_tenant_is_404_and_untouched(desk: Make, owner_engine: Engine) -> None:
    _, admin_a = desk("admin")
    other, _ = desk("agent")
    other_id = uid(owner_engine, other.email)
    assert patch(admin_a, other_id, "admin").status_code == 404
    assert delete(admin_a, other_id).status_code == 404
    after = row(owner_engine, other_id)
    assert (after.role, after.status) == ("agent", "active")
    assert audit(owner_engine, other.tenant_id) == []


def test_the_admin_cannot_change_their_own_role_or_remove_themselves(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    add_colleague(owner_engine, person.tenant_id, role="admin")  # a second admin exists
    me = uid(owner_engine, person.email)
    for response in (patch(client, me, "agent"), delete(client, me)):
        assert response.status_code == 409
        assert response.json()["code"] == "cannot_change_self"
    assert (row(owner_engine, me).role, row(owner_engine, me).status) == ("admin", "active")
    assert audit(owner_engine, person.tenant_id) == []


# ---- last admin -----------------------------------------------------------------------


def test_with_two_admins_one_can_demote_the_other(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    second = uid(owner_engine, add_colleague(owner_engine, person.tenant_id, role="admin").email)
    assert patch(client, second, "agent").status_code == 200
    assert row(owner_engine, second).role == "agent"


def test_with_two_admins_one_can_remove_the_other(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    second = uid(owner_engine, add_colleague(owner_engine, person.tenant_id, role="admin").email)
    assert delete(client, second).status_code == 204


def test_the_service_refuses_to_demote_or_remove_the_last_active_admin(
    desk: Make, owner_engine: Engine, app_engine: Engine
) -> None:
    """A caller who is not themselves an admin (an old session, a script) still cannot empty it."""
    from zyrox.team import change_role, remove  # built in PR 3a

    person, _ = desk("admin")
    helper = uid(
        owner_engine, add_colleague(owner_engine, person.tenant_id, role="supervisor").email
    )
    only_admin = uid(owner_engine, person.email)
    with (
        pytest.raises(AuthError) as demote,
        tenant_session(app_engine, person.tenant_id) as session,
    ):
        change_role(session, person.tenant_id, helper, only_admin, "agent", uuid4().hex)
    assert (demote.value.status, demote.value.code) == (409, "last_admin")
    with (
        pytest.raises(AuthError) as gone,
        tenant_session(app_engine, person.tenant_id) as session,
    ):
        remove(session, person.tenant_id, helper, only_admin, uuid4().hex)
    assert (gone.value.status, gone.value.code) == (409, "last_admin")
    after = row(owner_engine, only_admin)
    assert (after.role, after.status) == ("admin", "active")
    assert audit(owner_engine, person.tenant_id) == []


def test_a_disabled_admin_does_not_count_as_another_admin(
    desk: Make, owner_engine: Engine, app_engine: Engine
) -> None:
    from zyrox.team import remove  # built in PR 3a

    person, _ = desk("admin")
    add_colleague(owner_engine, person.tenant_id, role="admin", status="disabled")
    helper = uid(
        owner_engine, add_colleague(owner_engine, person.tenant_id, role="supervisor").email
    )
    with (
        pytest.raises(AuthError) as error,
        tenant_session(app_engine, person.tenant_id) as session,
    ):
        remove(session, person.tenant_id, helper, uid(owner_engine, person.email), uuid4().hex)
    assert error.value.code == "last_admin"


def test_two_admins_demoting_each_other_at_once_never_leave_zero_admins(
    desk: Make, owner_engine: Engine
) -> None:
    first, client_1 = desk("admin")
    second_person = add_colleague(owner_engine, first.tenant_id, role="admin")
    client_2 = TestClient(app)
    sign_in_fully(client_2, second_person)
    id_1, id_2 = uid(owner_engine, first.email), uid(owner_engine, second_person.email)
    gate = threading.Barrier(2)
    answers: list[int] = []

    def go(client: TestClient, target: UUID) -> None:
        gate.wait()
        answers.append(patch(client, target, "agent").status_code)

    threads = [
        threading.Thread(target=go, args=(client_1, id_2)),
        threading.Thread(target=go, args=(client_2, id_1)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with owner_engine.connect() as c:
        admins = c.execute(
            text(
                "select count(*) from users"
                " where tenant_id = :t and role = 'admin' and status = 'active'"
            ),
            {"t": first.tenant_id},
        ).scalar_one()
    assert admins >= 1
    assert sorted(answers) in ([200, 403], [200, 409], [403, 409], [409, 409])
    assert answers.count(200) <= 1


# ---- remove ---------------------------------------------------------------------------


def test_removing_a_person_disables_them_and_hides_them_from_the_list(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    colleague = add_colleague(owner_engine, person.tenant_id)
    target = uid(owner_engine, colleague.email)
    assert str(target) in listed_ids(client)
    response = delete(client, target)
    assert response.status_code == 204 and response.content == b""
    after = row(owner_engine, target)
    assert after.status == "disabled" and after.invite_token_hash is None
    assert after.invite_expires_at is None
    assert str(target) not in listed_ids(client)


def test_a_removed_person_loses_access_at_once_and_their_sessions_are_revoked(
    desk: Make, owner_engine: Engine
) -> None:
    person, admin = desk("admin")
    colleague = add_colleague(owner_engine, person.tenant_id, role="supervisor")
    theirs = TestClient(app)
    sign_in_fully(theirs, colleague)
    assert theirs.get(USERS).status_code == 200
    target = uid(owner_engine, colleague.email)
    assert delete(admin, target).status_code == 204
    assert theirs.get(USERS).status_code == 401
    with owner_engine.connect() as c:
        open_sessions = c.execute(
            text("select count(*) from user_sessions where user_id = :u and revoked_at is null"),
            {"u": target},
        ).scalar_one()
    assert open_sessions == 0


def test_removing_an_invited_person_clears_the_link(desk: Make, owner_engine: Engine) -> None:
    _, client = desk("admin")
    made = invite(client).json()["user"]["id"]
    assert delete(client, made).status_code == 204
    assert row(owner_engine, UUID(made)).invite_token_hash is None


# ---- audit and logs -------------------------------------------------------------------


def test_each_successful_change_writes_exactly_one_audit_row(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    actor = uid(owner_engine, person.email)
    made = invite(client, role="reviewer").json()["user"]["id"]
    assert patch(client, made, "agent").status_code == 200
    assert delete(client, made).status_code == 204
    events = audit(owner_engine, person.tenant_id)
    assert [e.action for e in events] == ["users.invite", "users.role_change", "users.remove"]
    for e in events:
        assert e.actor_kind == "user" and e.actor_user_id == actor
        assert e.subject_type == "user" and str(e.subject_id) == made
        assert e.tenant_id == person.tenant_id
        assert e.result in {"ok", "success", "allowed", "done"}
        assert len(e.trace_id) == 32 and UUID(e.trace_id).hex == e.trace_id
    assert events[0].detail == {"role": "reviewer"}
    assert events[1].detail == {"old_role": "reviewer", "new_role": "agent"}
    assert events[2].detail == {}
    assert len({e.trace_id for e in events}) == 3


def test_audit_rows_hold_no_name_email_or_token(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    email = f"leak-{uuid4().hex[:6]}@example.test"
    response = invite(client, email)
    token = token_of(response)
    made = response.json()["user"]["id"]
    patch(client, made, "reviewer")
    delete(client, made)
    blob = json.dumps(
        [[str(v) for v in e] for e in audit(owner_engine, person.tenant_id)], default=str
    )
    for secret in (email, NAME, token, person.email, "@"):
        assert secret not in blob


def test_a_refused_change_leaves_no_audit_row(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    assert invite(client, person.email).status_code == 409
    assert patch(client, uuid4(), "agent").status_code == 404
    assert delete(client, uuid4()).status_code == 404
    assert audit(owner_engine, person.tenant_id) == []


def test_logs_for_all_three_calls_hold_no_email_or_name(
    desk: Make, caplog: pytest.LogCaptureFixture
) -> None:
    person, client = desk("admin")
    email = f"logs-{uuid4().hex[:6]}@example.test"
    with caplog.at_level(logging.DEBUG):
        response = invite(client, email)
        token = token_of(response)
        made = response.json()["user"]["id"]
        patch(client, made, "reviewer")
        delete(client, made)
    for secret in (email, NAME, token, person.email, "Test Person"):
        assert secret not in caplog.text


def test_the_changes_of_one_tenant_never_show_in_another(desk: Make, owner_engine: Engine) -> None:
    person_a, admin_a = desk("admin")
    person_b, admin_b = desk("admin")
    made = invite(admin_a).json()["user"]["id"]
    assert made not in listed_ids(admin_b)
    assert audit(owner_engine, person_b.tenant_id) == []
    assert len(audit(owner_engine, person_a.tenant_id)) == 1
