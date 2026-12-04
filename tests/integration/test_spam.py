"""The spam check job and the /spam endpoints on the real database and S3 (ADR-0007)."""

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.helpers import API, Person, csrf, events, sign_in_fully
from zyrox.common.storage import ObjectStore
from zyrox.connectors import rest
from zyrox.connectors.base import ChannelAccountRef, RawMessage
from zyrox.ingest import ingest
from zyrox.preprocess import make_handler as preprocess_handler
from zyrox.queue import run_once
from zyrox.spam import make_handler as spam_handler

Admin = tuple[Person, ChannelAccountRef]
EMAILS = Path(__file__).resolve().parents[1] / "fixtures" / "emails"


@pytest.fixture
def admin(
    make_person: Callable[..., Person], app_engine: Engine, owner_engine: Engine
) -> Iterator[tuple[Person, ChannelAccountRef]]:
    person = make_person(role="admin")
    account_id, _ = rest.create_account(
        app_engine, person.tenant_id, f"in-{uuid4().hex[:6]}@a.test"
    )
    yield person, ChannelAccountRef(account_id, person.tenant_id, "rest", "connected")
    with owner_engine.begin() as c:
        for table in (
            "jobs",
            "spam_verdicts",
            "sender_blocklist",
            "inbound_messages",
            "channel_accounts",
        ):
            c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": person.tenant_id})  # noqa: S608


def process(app_engine: Engine, store: ObjectStore, account: ChannelAccountRef, name: str) -> UUID:
    data = (EMAILS / f"{name}.eml").read_bytes()
    result = ingest(app_engine, store, account, RawMessage(name, data, datetime.now(UTC)))
    assert result.message_id is not None
    handlers = {"preprocess": preprocess_handler(store), "spam_check": spam_handler(store)}
    while run_once(app_engine, handlers):
        pass
    return result.message_id


def state(owner_engine: Engine, message_id: UUID) -> str:
    with owner_engine.connect() as c:
        return str(
            c.execute(
                text("select state from inbound_messages where id = :i"), {"i": message_id}
            ).scalar_one()
        )


def jobs(owner_engine: Engine, tenant: UUID, kind: str) -> int:
    with owner_engine.connect() as c:
        return int(
            c.execute(
                text("select count(*) from jobs where tenant_id = :t and kind = :k"),
                {"t": tenant, "k": kind},
            ).scalar_one()
        )


def test_clean_mail_is_queued_for_classification(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    message = process(app_engine, store, account, "gmail_reply_plain")
    assert state(owner_engine, message) == "ready"
    assert jobs(owner_engine, person.tenant_id, "classify") == 1


def test_spam_never_reaches_classification(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    message = process(app_engine, store, account, "auto_reply")
    assert state(owner_engine, message) == "spam"
    assert jobs(owner_engine, person.tenant_id, "classify") == 0
    with owner_engine.connect() as c:
        row = c.execute(
            text("select verdict, reason, filters from spam_verdicts where tenant_id = :t"),
            {"t": person.tenant_id},
        ).one()
    assert (row.verdict, row.reason) == ("automated", "auto_reply")
    assert row.filters == ["F3:auto_reply_header"]


def test_suspect_mail_is_recorded_but_still_classified(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    message = process(app_engine, store, account, "authentication_results")
    assert state(owner_engine, message) == "ready"
    assert jobs(owner_engine, person.tenant_id, "classify") == 1


def test_the_job_is_safe_to_run_twice(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    process(app_engine, store, account, "auto_reply")
    with owner_engine.begin() as c:
        c.execute(
            text("update jobs set status = 'pending' where tenant_id = :t and kind = 'spam_check'"),
            {"t": person.tenant_id},
        )
    run_once(app_engine, {"spam_check": spam_handler(store)})
    with owner_engine.connect() as c:
        assert (
            c.execute(
                text("select count(*) from spam_verdicts where tenant_id = :t"),
                {"t": person.tenant_id},
            ).scalar_one()
            == 1
        )


def test_spam_endpoints_end_to_end(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    process(app_engine, store, account, "auto_reply")
    process(app_engine, store, account, "gmail_reply_plain")
    client = TestClient(app)
    sign_in_fully(client, person)
    listed = client.get(f"{API}/spam").json()
    (item,) = listed["items"]
    assert item["reason"] == "auto_reply"
    assert item["from_email"] == "noreply@bigshop.example"
    assert client.get(f"{API}/spam?reason=bounce").json()["items"] == []
    assert client.get(f"{API}/spam/stats").json() == {
        "stopped_today": 1,
        "released_7d": 0,
        "viruses_today": 0,
    }

    # release puts it back exactly once
    assert client.post(f"{API}/spam/{item['id']}/release", headers=csrf(client)).status_code == 204
    assert client.post(f"{API}/spam/{item['id']}/release", headers=csrf(client)).status_code == 204
    assert jobs(owner_engine, person.tenant_id, "classify") == 2  # the clean mail and the release
    assert client.get(f"{API}/spam").json()["items"] == []
    assert client.get(f"{API}/spam/stats").json()["released_7d"] == 1
    assert ("spam.release", "ok") in events(owner_engine, person.tenant_id)


def test_block_sender_stops_the_next_mail(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    process(app_engine, store, account, "auto_reply")
    client = TestClient(app)
    sign_in_fully(client, person)
    (item,) = client.get(f"{API}/spam").json()["items"]
    response = client.post(
        f"{API}/spam/{item['id']}/block-sender", json={"scope": "domain"}, headers=csrf(client)
    )
    assert response.status_code == 204
    with owner_engine.connect() as c:
        patterns = (
            c.execute(
                text("select pattern from sender_blocklist where tenant_id = :t"),
                {"t": person.tenant_id},
            )
            .scalars()
            .all()
        )
    assert patterns == ["@bigshop.example"]
    data = (
        (EMAILS / "auto_reply.eml")
        .read_bytes()
        .replace(b"Auto-Submitted: auto-replied\n", b"")
        .replace(b"X-Autoreply: yes\n", b"")
        .replace(b"List-Unsubscribe: <mailto:unsub@bigshop.example>\n", b"")
        .replace(b"Precedence: bulk\n", b"")
    )
    result = ingest(
        app_engine,
        store,
        account,
        RawMessage("again", data.replace(b"auto1@", b"auto2@"), datetime.now(UTC)),
    )
    handlers = {"preprocess": preprocess_handler(store), "spam_check": spam_handler(store)}
    while run_once(app_engine, handlers):
        pass
    assert result.message_id is not None
    assert state(owner_engine, result.message_id) == "spam"
    with owner_engine.connect() as c:
        assert (
            json.dumps(
                c.execute(
                    text("select filters from spam_verdicts where inbound_message_id = :m"),
                    {"m": result.message_id},
                ).scalar_one()
            )
            == '["F4:blocklist"]'
        )


def test_a_virus_cannot_be_released_and_a_reviewer_cannot_release(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    make_person: Callable[..., Person],
) -> None:
    person, account = admin
    message = process(app_engine, store, account, "auto_reply")
    with owner_engine.begin() as c:
        verdict_id = c.execute(
            text(
                "update spam_verdicts set reason = 'virus', verdict = 'spam'"
                " where inbound_message_id = :m returning id"
            ),
            {"m": message},
        ).scalar_one()
    client = TestClient(app)
    sign_in_fully(client, person)
    assert client.post(f"{API}/spam/{verdict_id}/release", headers=csrf(client)).status_code == 409
    assert client.get(f"{API}/spam/stats").json()["viruses_today"] == 1
    reviewer = make_person(role="reviewer")
    other = TestClient(app)
    sign_in_fully(other, reviewer)
    assert other.get(f"{API}/spam").status_code == 200
    assert other.post(f"{API}/spam/{verdict_id}/release", headers=csrf(other)).status_code == 403
    assert (
        other.post(
            f"{API}/spam/{verdict_id}/block-sender", json={"scope": "address"}, headers=csrf(other)
        ).status_code
        == 403
    )
    assert client.post(f"{API}/spam/not-a-number/release", headers=csrf(client)).status_code == 404
