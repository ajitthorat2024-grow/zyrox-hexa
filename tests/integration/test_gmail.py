"""The Gmail connector against a fake Google, on the real database and S3 (ADR-0009)."""

import logging
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
from uuid import UUID

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api import gmail_routes
from apps.api.gmail_routes import get_oauth, get_push_key
from apps.api.main import app
from tests.fakes.google import ADDRESS, FakeGoogle
from tests.integration.helpers import API, Person, events, sign_in_fully
from zyrox.common import secrets
from zyrox.common.config import Settings
from zyrox.common.storage import ObjectStore
from zyrox.connectors import gmail, pubsub
from zyrox.connectors import gmail_api as api
from zyrox.connectors.gmail_api import GmailError, OutOfBudget, UnitLimiter
from zyrox.ingest import ingest
from zyrox.ingest import service as ingest_service
from zyrox.queue import PermanentError

CLIENT_ID = "test-client-id.apps.googleusercontent.com"
AUDIENCE = "https://hooks.example.test/hooks/gmail/pubsub"
PUSH_SA = "pubsub-push@project.iam.gserviceaccount.com"
TOPIC = "projects/p/topics/gmail-inbound"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def mail(n: int) -> bytes:
    return (
        f"From: Asha Rao <asha{n}@example.test>\r\nTo: {ADDRESS}\r\nSubject: Message {n}\r\n"
        f"Message-ID: <gm-{n}@example.test>\r\n\r\nPlease help with order {n}\r\n"
    ).encode()


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Settings:
    config = Settings(
        google_client_id=CLIENT_ID,
        google_client_secret="x" * 20,
        gmail_pubsub_topic=TOPIC,
        gmail_pubsub_audience=AUDIENCE,
        gmail_pubsub_service_account=PUSH_SA,
        secrets_dir=str(tmp_path / "store"),
    )
    for module in (gmail_routes, gmail, secrets):
        monkeypatch.setattr(module, "get_settings", lambda: config)
    return config


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle()


class Mailbox:
    def __init__(self, engine: Engine, owner: Engine, tenant: UUID, account: UUID,
                 google: FakeGoogle) -> None:  # fmt: skip
        self.engine, self.owner, self.tenant, self.account, self.google = (
            engine, owner, tenant, account, google,
        )  # fmt: skip

    def sync(self, store: ObjectStore) -> Any:
        return gmail.sync_once(self.engine, store, self.tenant, self.account, self.google.client)

    def cursor(self) -> str | None:
        with self.owner.connect() as c:
            value = c.execute(
                text("select cursor_value from sync_cursors where channel_account_id = :a"),
                {"a": self.account},
            ).scalar()
        return None if value is None else str(value)

    def external_ids(self) -> list[str]:
        with self.owner.connect() as c:
            rows = c.execute(
                text("select external_id from inbound_messages where tenant_id = :t order by 1"),
                {"t": self.tenant},
            )
            return [r[0] for r in rows]

    def account_row(self) -> Any:
        with self.owner.connect() as c:
            return c.execute(
                text("select status, last_error, secret_ref from channel_accounts where id = :a"),
                {"a": self.account},
            ).one()


@pytest.fixture
def box(
    settings: Settings,
    google: FakeGoogle,
    make_person: Callable[..., Person],
    app_engine: Engine,
    owner_engine: Engine,
) -> Iterator[Mailbox]:
    person = make_person(role="admin")
    account = gmail.connect_account(app_engine, person.tenant_id, ADDRESS, "refresh-1")
    yield Mailbox(app_engine, owner_engine, person.tenant_id, account, google)
    with owner_engine.begin() as c:
        for table in ("jobs", "inbound_messages", "sync_cursors", "channel_accounts"):
            c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": person.tenant_id})  # noqa: S608


# --- syncing ---------------------------------------------------------------------------------


def test_the_first_check_reads_recent_mail_and_sets_the_bookmark_from_before_the_listing(
    box: Mailbox, store: ObjectStore
) -> None:
    for n in (1, 2, 3):
        box.google.deliver(f"m{n}", mail(n))
    start = str(box.google.history_id)
    result = box.sync(store)
    assert (result.stored, result.more) == (3, False)
    assert box.external_ids() == ["m1", "m2", "m3"]
    assert box.cursor() == start
    row = box.account_row()
    assert (row.status, row.last_error) == ("connected", None)


def test_later_checks_read_only_what_history_adds_across_pages(
    box: Mailbox, store: ObjectStore
) -> None:
    box.google.deliver("m1", mail(1))
    box.sync(store)
    for n in (2, 3, 4, 5):  # more than one page (the fake pages by two)
        box.google.deliver(f"m{n}", mail(n))
    gets_before = box.google.count("GET /gmail/v1/users/me/messages/")
    result = box.sync(store)
    assert result.stored == 4
    assert box.google.count("GET /gmail/v1/users/me/messages/") - gets_before == 4  # not m1 again
    assert box.cursor() == str(box.google.history_id)
    assert box.sync(store).stored == 0  # nothing new


def test_the_bookmark_moves_only_after_the_messages_are_stored(
    box: Mailbox, store: ObjectStore
) -> None:
    box.google.deliver("m0", mail(0))
    box.sync(store)
    before = box.cursor()
    for n in (1, 2, 3):
        box.google.deliver(f"m{n}", mail(n))
    real = ingest
    calls = {"n": 0}

    def flaky(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 3:  # m1 and m2 are page one; m3 is on page two and fails
            raise RuntimeError("storage went away")
        return real(*args, **kwargs)

    with patch("zyrox.connectors.gmail.ingest", flaky), pytest.raises(RuntimeError):
        box.sync(store)
    assert box.external_ids() == ["m0", "m1", "m2"]
    assert box.cursor() not in (None, before)  # page one is behind us
    assert int(box.cursor() or 0) < box.google.history_id  # but not past the failed message
    gets = box.google.count("GET /gmail/v1/users/me/messages/")
    assert box.sync(store).stored == 1  # resumes with m3 only
    assert box.google.count("GET /gmail/v1/users/me/messages/") - gets == 1
    assert box.external_ids() == ["m0", "m1", "m2", "m3"]
    assert box.cursor() == str(box.google.history_id)


def test_an_expired_bookmark_resyncs_without_duplicates(box: Mailbox, store: ObjectStore) -> None:
    box.google.deliver("m1", mail(1))
    box.sync(store)
    box.google.deliver("m2", mail(2))
    box.google.forgotten_before = box.google.history_id + 1  # Gmail no longer has our bookmark
    result = box.sync(store)
    assert result.stored == 1  # m2 only; m1 is known
    assert box.external_ids() == ["m1", "m2"]
    assert box.cursor() == str(box.google.history_id)


def test_a_message_deleted_before_it_is_fetched_is_skipped(
    box: Mailbox, store: ObjectStore
) -> None:
    box.google.deliver("m1", mail(1))
    box.sync(store)
    box.google.deliver("m2", mail(2))
    box.google.deliver("m3", mail(3))
    box.google.delete("m2")
    assert box.sync(store).stored == 1
    assert box.external_ids() == ["m1", "m3"]


def test_a_refused_refresh_token_asks_for_a_reconnect_and_stops_retrying(
    box: Mailbox, store: ObjectStore
) -> None:
    box.google.refresh_ok = False
    with pytest.raises(PermanentError):
        box.sync(store)
    row = box.account_row()
    assert (row.status, row.last_error) == ("error", "ReauthNeeded")
    with box.owner.connect() as c:
        due = c.execute(text("select id from sync_accounts_due('gmail')")).scalars().all()
    assert box.account not in due


def test_a_temporary_failure_keeps_the_mailbox_and_retries(
    box: Mailbox, store: ObjectStore
) -> None:
    box.google.deliver("m1", mail(1))
    broken = patch.object(api.GmailApi, "profile", side_effect=GmailError("status 503"))
    with broken, pytest.raises(GmailError):
        box.sync(store)
    row = box.account_row()
    assert (row.status, row.last_error) == ("pending", "GmailError")
    assert box.sync(store).stored == 1


def test_the_quota_limiter_stops_a_check_and_it_carries_on_later(
    box: Mailbox, store: ObjectStore
) -> None:
    for n in (1, 2, 3):
        box.google.deliver(f"m{n}", mail(n))
    now = {"t": 0.0}
    tight = UnitLimiter(per_minute=130, clock=lambda: now["t"])  # profile + list + two messages
    api._LIMITERS[str(box.account)] = tight
    first = box.sync(store)
    assert first.more is True
    assert 0 < len(box.external_ids()) < 3
    assert box.cursor() is None  # the first pass never finished, so no bookmark yet
    now["t"] += 120.0  # the bucket refills
    second = box.sync(store)
    assert second.more is False
    assert box.external_ids() == ["m1", "m2", "m3"]
    assert box.cursor() is not None


def test_a_message_over_the_limit_is_skipped_and_recorded(
    box: Mailbox, store: ObjectStore, caplog: pytest.LogCaptureFixture
) -> None:
    box.google.deliver("big", mail(1))
    box.google.deliver("small", mail(2))
    with (
        patch.object(ingest_service, "MAX_BYTES", 50),
        patch.object(gmail, "MAX_BYTES", 50),
        caplog.at_level(logging.WARNING, logger="zyrox.imap"),
    ):
        result = box.sync(store)
    assert result.too_large == 2
    assert box.external_ids() == []
    with box.owner.connect() as c:
        found = c.execute(
            text(
                "select actor_kind, result, detail from audit_events where tenant_id = :t"
                " and action = 'ingest.skipped_too_large'"
            ),
            {"t": box.tenant},
        ).all()
    assert len(found) == 2
    assert all(e.actor_kind == "system" and e.result == "skipped" for e in found)
    assert {e.detail["channel"] for e in found} == {"gmail"}
    assert {e.detail["message_id"] for e in found} == {"big", "small"}
    assert any("gmail_message_too_large" in r.getMessage() for r in caplog.records)


def test_the_limiter_refills_over_time_and_never_waits() -> None:
    now = {"t": 0.0}
    limiter = UnitLimiter(per_minute=600, clock=lambda: now["t"])
    assert limiter.take(600) and not limiter.take(1)
    now["t"] += 6.0  # 10 units a second
    assert limiter.take(60) and not limiter.take(1)
    now["t"] += 1000.0
    assert limiter.take(600) and not limiter.take(1)  # capped at one minute's worth


def test_out_of_budget_is_raised_not_slept() -> None:
    limiter = UnitLimiter(per_minute=10, clock=lambda: 0.0)
    gmail_api = api.GmailApi("t", FakeGoogle().client, limiter)
    with pytest.raises(OutOfBudget):
        gmail_api.watch("topic")  # costs 100


# --- the watch -------------------------------------------------------------------------------


def test_renewing_the_watch_records_when_it_lapses_and_due_ones_are_scheduled(
    box: Mailbox, app_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    with box.owner.begin() as c:  # connecting already queued one; start clean
        c.execute(text("delete from jobs where tenant_id = :t"), {"t": box.tenant})
    assert gmail.schedule_watch(app_engine) >= 1  # a new mailbox has no watch yet
    assert gmail.schedule_watch(app_engine) == 0  # and it is not queued twice
    expires = gmail.renew_watch(app_engine, box.tenant, box.account, box.google.client)
    assert expires is not None and expires.year == 2030
    with box.owner.connect() as c:
        stored = c.execute(
            text("select watch_expires_at from sync_cursors where channel_account_id = :a"),
            {"a": box.account},
        ).scalar_one()
        queued = (
            c.execute(text("select id from watch_accounts_due('gmail', interval '48 hours')"))
            .scalars()
            .all()
        )
    assert stored == expires
    assert box.account not in queued  # years away, so not due


def test_without_a_topic_there_is_no_watch_and_nothing_is_scheduled(
    box: Mailbox, app_engine: Engine, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    quiet = Settings(secrets_dir=settings.secrets_dir)
    monkeypatch.setattr("zyrox.connectors.gmail.get_settings", lambda: quiet)
    assert gmail.renew_watch(app_engine, box.tenant, box.account, box.google.client) is None
    assert gmail.schedule_watch(app_engine) == 0


def test_every_mailbox_is_polled_once_per_check_and_not_doubled(
    box: Mailbox, app_engine: Engine
) -> None:
    gmail.schedule_sync(app_engine)  # connect_account already queued one
    with box.owner.connect() as c:
        n = c.execute(
            text("select count(*) from jobs where tenant_id = :t and kind = 'gmail_sync'"),
            {"t": box.tenant},
        ).scalar_one()
    assert n == 1


# --- connecting a mailbox --------------------------------------------------------------------


class FakeOAuth(gmail_routes.GoogleOAuth):
    def __init__(self) -> None:
        self.token = api.Tokens("access-1", "refresh-1", "", "openid email " + api.SCOPE)

    def exchange(self, code: str, verifier: str) -> api.Tokens:
        return self.token

    def signing_key(self, id_token: str) -> Any:
        return KEY.public_key()


def id_token(email: str, nonce: str) -> str:
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com", "aud": CLIENT_ID, "sub": "sub-1", "email": email,
        "email_verified": True, "nonce": nonce, "iat": now, "exp": now + 300,
    }  # fmt: skip
    return jwt.encode(claims, KEY, algorithm="RS256")


@pytest.fixture
def oauth(settings: Settings) -> Iterator[FakeOAuth]:
    fake = FakeOAuth()
    app.dependency_overrides[get_oauth] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_oauth, None)


@pytest.fixture
def admin_client(
    settings: Settings, make_person: Callable[..., Person], app_engine: Engine, owner_engine: Engine
) -> Iterator[tuple[TestClient, Person]]:
    person = make_person(role="admin")
    client = TestClient(app)
    sign_in_fully(client, person)
    yield client, person
    with owner_engine.begin() as c:
        for table in ("jobs", "sync_cursors", "channel_accounts"):
            c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": person.tenant_id})  # noqa: S608


def begin(client: TestClient) -> tuple[str, str]:
    response = client.get(f"{API}/connectors/google/start", follow_redirects=False)
    assert response.status_code == 302
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query["access_type"] == ["offline"] and query["prompt"] == ["consent"]
    assert api.SCOPE in query["scope"][0] and "openid" in query["scope"][0]
    assert query["redirect_uri"] == ["http://localhost:3000/api/v1/connectors/google/callback"]
    assert query["code_challenge_method"] == ["S256"]
    return query["state"][0], query["nonce"][0]


def finish(client: TestClient, state: str) -> str:
    response = client.get(
        f"{API}/connectors/google/callback", params={"code": "c", "state": state},
        follow_redirects=False,
    )  # fmt: skip
    assert response.status_code == 302
    return str(response.headers["location"])


def test_connecting_a_mailbox_keeps_the_token_by_reference_and_queues_the_first_sync(
    admin_client: tuple[TestClient, Person],
    oauth: FakeOAuth,
    owner_engine: Engine,
    settings: Settings,
) -> None:
    client, person = admin_client
    state, nonce = begin(client)
    oauth.token = api.Tokens(
        "access-1", "refresh-xyz", id_token("Box@Gmail.test", nonce), oauth.token.scope
    )
    assert finish(client, state) == "/connectors?connected=gmail"
    with owner_engine.connect() as c:
        row = c.execute(
            text(
                "select type, address, status, secret_ref from channel_accounts"
                " where tenant_id = :t"
            ),
            {"t": person.tenant_id},
        ).one()
        kinds = sorted(
            c.execute(
                text("select kind from jobs where tenant_id = :t"), {"t": person.tenant_id}
            ).scalars()
        )
    assert (row.type, row.address, row.status) == ("gmail", "box@gmail.test", "pending")
    assert row.secret_ref.startswith("file:gmail-")  # a path, not the token
    assert "refresh-xyz" not in str(tuple(row))
    assert secrets.resolve(row.secret_ref) == "refresh-xyz"
    assert kinds == ["gmail_sync", "gmail_watch"]
    assert ("connector.gmail.connect", "ok") in events(owner_engine, person.tenant_id)

    # reconnecting the same mailbox updates it instead of making a second one
    state, nonce = begin(client)
    oauth.token = api.Tokens(
        "access-1", "refresh-new", id_token("box@gmail.test", nonce), oauth.token.scope
    )
    finish(client, state)
    with owner_engine.connect() as c:
        count = c.execute(
            text("select count(*) from channel_accounts where tenant_id = :t"),
            {"t": person.tenant_id},
        ).scalar_one()
    assert count == 1
    assert secrets.resolve(row.secret_ref) == "refresh-new"


def test_a_connect_without_a_refresh_token_or_the_gmail_scope_is_refused(
    admin_client: tuple[TestClient, Person], oauth: FakeOAuth, owner_engine: Engine
) -> None:
    client, person = admin_client
    state, nonce = begin(client)
    oauth.token = api.Tokens(
        "a", None, id_token("x@gmail.test", nonce), "openid email " + api.SCOPE
    )
    assert finish(client, state) == "/connectors?error=gmail_no_refresh_token"
    state, nonce = begin(client)
    oauth.token = api.Tokens("a", "r", id_token("x@gmail.test", nonce), "openid email")
    assert finish(client, state) == "/connectors?error=gmail_scope"
    state, _ = begin(client)
    assert finish(client, "wrong-state") == "/connectors?error=gmail_state"
    with owner_engine.connect() as c:
        assert (
            c.execute(
                text("select count(*) from channel_accounts where tenant_id = :t"),
                {"t": person.tenant_id},
            ).scalar_one()
            == 0
        )


def test_only_an_admin_can_connect_a_mailbox(
    settings: Settings, make_person: Callable[..., Person], oauth: FakeOAuth
) -> None:
    agent = make_person(role="agent")
    client = TestClient(app)
    sign_in_fully(client, agent)
    assert client.get(f"{API}/connectors/google/start", follow_redirects=False).status_code == 403
    assert (
        TestClient(app).get(f"{API}/connectors/google/start", follow_redirects=False).status_code
        == 401
    )


# --- the push webhook ------------------------------------------------------------------------


@pytest.fixture
def push(settings: Settings) -> Iterator[TestClient]:
    app.dependency_overrides[get_push_key] = lambda: lambda token: KEY.public_key()
    yield TestClient(app)
    app.dependency_overrides.pop(get_push_key, None)


def push_token(**changes: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": "https://accounts.google.com", "aud": AUDIENCE, "email": PUSH_SA,
        "email_verified": True, "iat": now, "exp": now + 300,
    }  # fmt: skip
    claims.update(changes)
    return jwt.encode(claims, KEY, algorithm="RS256")


def note(address: str = ADDRESS) -> dict[str, Any]:
    import base64
    import json

    data = base64.b64encode(
        json.dumps({"emailAddress": address, "historyId": 1234}).encode()
    ).decode()
    return {"message": {"data": data, "messageId": "1"}, "subscription": "s"}


def send(client: TestClient, token: str | None, body: Any = None) -> Any:
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return client.post(
        "/hooks/gmail/pubsub", json=note() if body is None else body, headers=headers
    )


def sync_jobs(owner: Engine, tenant: UUID) -> int:
    with owner.connect() as c:
        return int(
            c.execute(
                text(
                    "select count(*) from jobs where tenant_id = :t and kind = 'gmail_sync'"
                    " and status = 'pending'"
                ),
                {"t": tenant},
            ).scalar_one()
        )


def test_a_signed_push_queues_one_sync_and_answers_204(push: TestClient, box: Mailbox) -> None:
    with box.owner.begin() as c:  # start with no waiting job
        c.execute(text("delete from jobs where tenant_id = :t"), {"t": box.tenant})
    assert send(push, push_token()).status_code == 204
    assert send(push, push_token()).status_code == 204  # a second push is absorbed
    assert sync_jobs(box.owner, box.tenant) == 1


@pytest.mark.parametrize(
    "token",
    [
        None,
        "garbage",
        push_token(aud="https://elsewhere.example.test"),
        push_token(email="attacker@project.iam.gserviceaccount.com"),
        push_token(email_verified=False),
        push_token(iss="https://evil.example.test"),
        push_token(exp=int(time.time()) - 10),
    ],
)
def test_an_unsigned_or_wrong_push_is_refused_and_queues_nothing(
    push: TestClient, box: Mailbox, token: str | None
) -> None:
    with box.owner.begin() as c:
        c.execute(text("delete from jobs where tenant_id = :t"), {"t": box.tenant})
    assert send(push, token).status_code == 401
    assert sync_jobs(box.owner, box.tenant) == 0


def test_a_token_signed_with_another_key_is_refused(push: TestClient, box: Mailbox) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())
    forged = jwt.encode(
        {"iss": "https://accounts.google.com", "aud": AUDIENCE, "email": PUSH_SA,
         "email_verified": True, "iat": now, "exp": now + 300},
        other, algorithm="RS256",
    )  # fmt: skip
    assert send(push, forged).status_code == 401


def test_unknown_mailboxes_and_unreadable_notes_are_acknowledged_not_retried(
    push: TestClient, box: Mailbox
) -> None:
    with box.owner.begin() as c:
        c.execute(text("delete from jobs where tenant_id = :t"), {"t": box.tenant})
    assert send(push, push_token(), note("nobody@gmail.test")).status_code == 204
    assert send(push, push_token(), {"message": {"data": "!!not-base64!!"}}).status_code == 204
    assert send(push, push_token(), {"unexpected": True}).status_code == 204
    assert sync_jobs(box.owner, box.tenant) == 0


def test_push_is_off_until_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    quiet = Settings()
    monkeypatch.setattr(gmail_routes, "get_settings", lambda: quiet)
    app.dependency_overrides[get_push_key] = lambda: lambda token: KEY.public_key()
    try:
        assert send(TestClient(app), push_token()).status_code == 404
    finally:
        app.dependency_overrides.pop(get_push_key, None)
    assert pubsub.verify_push(quiet, "Bearer x", lambda t: KEY.public_key()) is False


def test_the_secret_store_refuses_odd_names_and_outside_local(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    for bad in ("../escape", "a/b", ".hidden", "", "x" * 200):
        with pytest.raises(secrets.SecretUnavailable):
            secrets.resolve(f"file:{bad}")
    prod = Settings(environment="production", app_secret_key="y" * 40)
    monkeypatch.setattr(secrets, "get_settings", lambda: prod)
    with pytest.raises(secrets.SecretUnavailable):
        secrets.store_secret("name", "value")
    with pytest.raises(secrets.SecretUnavailable):
        secrets.resolve("file:name")


# --- the mailbox is never changed -----------------------------------------------------------


def test_the_connector_only_reads_and_asks_for_the_read_only_scope(
    box: Mailbox, store: ObjectStore, settings: Settings
) -> None:
    assert api.SCOPE.endswith("/gmail.readonly")
    for n in (1, 2, 3):
        box.google.deliver(f"m{n}", mail(n))
    box.sync(store)
    box.google.deliver("m4", mail(4))
    box.sync(store)  # history path
    box.google.forgotten_before = 10**9
    box.google.deliver("m5", mail(5))
    box.sync(store)  # 404 recovery path
    gmail.renew_watch(box.engine, box.tenant, box.account, box.google.client)

    calls = box.google.calls
    assert calls and any("/messages/" in c for c in calls)
    writes = [c for c in calls if not c.startswith("GET ")]
    # The only writes: the token exchange and the push-notification watch. Never a label, a
    # read flag, a move, a trash, a draft or a send.
    assert all(c.endswith("/token") or c.endswith("/watch") for c in writes), writes
    assert not any(word in c for c in calls for word in ("modify", "trash", "send", "drafts"))


def test_a_full_sync_logs_no_mail_text(
    box: Mailbox, store: ObjectStore, caplog: pytest.LogCaptureFixture
) -> None:
    box.google.deliver("m1", mail(1))
    with caplog.at_level(logging.DEBUG):
        box.sync(store)
    for private in ("Message 1", "Please help with order 1", "asha1@example.test", "Asha Rao"):
        assert private not in caplog.text
