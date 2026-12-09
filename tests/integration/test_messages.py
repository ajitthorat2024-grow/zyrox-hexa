"""The Inbox endpoints on the real database and S3 (S3 list and detail)."""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.deps import get_store
from apps.api.main import app
from tests.integration.helpers import API, Person, sign_in_fully
from zyrox.common.storage import ObjectStore
from zyrox.connectors import rest
from zyrox.connectors.base import ChannelAccountRef, RawMessage
from zyrox.ingest import ingest
from zyrox.preprocess import make_handler as preprocess_handler
from zyrox.queue import run_once
from zyrox.spam import make_handler as spam_handler

EMAILS = Path(__file__).resolve().parents[1] / "fixtures" / "emails"
Admin = tuple[Person, ChannelAccountRef]


@pytest.fixture(autouse=True)
def api_uses_the_test_bucket(store: ObjectStore) -> Iterator[None]:
    app.dependency_overrides[get_store] = lambda: store
    yield
    app.dependency_overrides.pop(get_store, None)


@pytest.fixture
def admin(
    make_person: Callable[..., Person], app_engine: Engine, owner_engine: Engine
) -> Iterator[Admin]:
    person = make_person(role="agent")
    account_id, _ = rest.create_account(
        app_engine, person.tenant_id, f"in-{uuid4().hex[:6]}@a.test"
    )
    yield person, ChannelAccountRef(account_id, person.tenant_id, "rest", "connected")
    with owner_engine.begin() as c:
        for table in ("jobs", "spam_verdicts", "inbound_messages", "channel_accounts"):
            c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": person.tenant_id})  # noqa: S608


def feed(app_engine: Engine, store: ObjectStore, account: ChannelAccountRef, name: str) -> str:
    data = (EMAILS / f"{name}.eml").read_bytes()
    result = ingest(app_engine, store, account, RawMessage(name, data, datetime.now(UTC)))
    handlers = {"preprocess": preprocess_handler(store), "spam_check": spam_handler(store)}
    while run_once(app_engine, handlers):
        pass
    return str(result.message_id)


def test_the_inbox_lists_clean_mail_and_hides_spam(
    app_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    wanted = feed(app_engine, store, account, "gmail_reply_plain")
    feed(app_engine, store, account, "auto_reply")  # spam: not listed
    client = TestClient(app)
    sign_in_fully(client, person)
    page = client.get(f"{API}/messages").json()
    (item,) = page["items"]
    assert item["id"] == wanted
    assert (item["from_email"], item["from_name"]) == ("asha@example.test", "Asha Rao")
    assert (item["topic"], item["status"]) == ("", "with_person")
    assert client.get(f"{API}/messages/topic-counts").json() == {"All": 1}
    assert client.get(f"{API}/messages/topic-counts?range=today").json() == {"All": 1}


def test_search_filters_and_paging(app_engine: Engine, store: ObjectStore, admin: Admin) -> None:
    person, account = admin
    for name in ("gmail_reply_plain", "hindi", "html_only"):
        feed(app_engine, store, account, name)
    client = TestClient(app)
    sign_in_fully(client, person)
    assert len(client.get(f"{API}/messages?q=refund").json()["items"]) == 1
    assert client.get(f"{API}/messages?q=100%25").json()["items"] == []  # % is not a wildcard
    assert client.get(f"{API}/messages?topic=Refund").json()["items"] == []
    first = client.get(f"{API}/messages?limit=2").json()
    assert len(first["items"]) == 2
    assert first["next_cursor"]
    second = client.get(f"{API}/messages?limit=2&cursor={first['next_cursor']}").json()
    assert len(second["items"]) == 1
    assert second["next_cursor"] is None
    seen = {i["id"] for i in first["items"]} | {i["id"] for i in second["items"]}
    assert len(seen) == 3
    assert client.get(f"{API}/messages?cursor=garbage").status_code == 400


def test_one_message_has_its_clean_text_and_no_invented_classification(
    app_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    message = feed(app_engine, store, account, "gmail_reply_plain")
    client = TestClient(app)
    sign_in_fully(client, person)
    found = client.get(f"{API}/messages/{message}").json()
    assert "no refund" in found["body_text"]
    assert "We have started" not in found["body_text"]  # the old mail is cut off
    assert found["classification"] is None
    assert found["customer"] is None
    assert found["reply"] is None
    assert found["attachments"] == []
    assert found["trace_id"]


def test_unknown_and_spam_messages_are_404(
    app_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    spam = feed(app_engine, store, account, "auto_reply")
    client = TestClient(app)
    sign_in_fully(client, person)
    assert client.get(f"{API}/messages/{spam}").status_code == 404
    assert client.get(f"{API}/messages/{uuid4()}").status_code == 404
    assert client.get(f"{API}/messages/not-a-uuid").status_code == 404


def test_a_signed_out_caller_gets_401() -> None:
    client = TestClient(app)
    assert client.get(f"{API}/messages").status_code == 401
    assert client.get(f"{API}/messages/{uuid4()}").status_code == 401


def test_another_tenant_never_sees_this_mail(
    app_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    make_person: Callable[..., Person],
) -> None:
    _, account = admin
    message = feed(app_engine, store, account, "gmail_reply_plain")
    outsider = make_person(role="admin")
    client = TestClient(app)
    sign_in_fully(client, outsider)
    assert client.get(f"{API}/messages").json()["items"] == []
    assert client.get(f"{API}/messages/{message}").status_code == 404
    assert client.get(f"{API}/messages/topic-counts").json() == {"All": 0}


def test_the_approval_count_is_real_and_zero_until_replies_can_be_drafted(admin: Admin) -> None:
    person, _ = admin
    client = TestClient(app)
    assert client.get(f"{API}/review-items/count").status_code == 401
    sign_in_fully(client, person)
    response = client.get(f"{API}/review-items/count")
    assert (response.status_code, response.json()) == (200, {"pending": 0})
