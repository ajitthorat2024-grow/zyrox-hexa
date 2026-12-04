"""Ingestion on the real database and S3 (ADR-0005): stored once, queued once, safe to replay."""

import hashlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.deps import get_store
from apps.api.main import app
from tests.integration.helpers import Person
from zyrox.common.storage import ObjectStore
from zyrox.connectors import rest
from zyrox.connectors.base import ChannelAccountRef, RawMessage
from zyrox.ingest import MAX_BYTES, TooLarge, ingest

MAIL = (
    b"From: Asha Rao <asha@example.test>\r\nTo: support@acme.example\r\n"
    b"Subject: Where is my refund?\r\nMessage-ID: <abc@example.test>\r\n\r\nPlease help.\r\n"
)


@dataclass(frozen=True)
class Mailbox:
    account: ChannelAccountRef
    key: str


@pytest.fixture
def mailbox(
    make_person: Callable[..., Person], app_engine: Engine, owner_engine: Engine
) -> Iterator[Mailbox]:
    tenant = make_person().tenant_id
    account_id, key = rest.create_account(app_engine, tenant, f"in-{uuid4().hex[:6]}@acme.test")
    yield Mailbox(ChannelAccountRef(account_id, tenant, "rest", "connected"), key)
    with owner_engine.begin() as c:
        for table in ("jobs", "inbound_messages", "channel_accounts"):
            c.execute(
                text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                {"t": tenant},
            )


def raw(external_id: str, data: bytes = MAIL) -> RawMessage:
    return RawMessage(external_id, data, datetime.now(UTC))


def rows(owner_engine: Engine, tenant: UUID, sql: str) -> list[dict[str, object]]:
    with owner_engine.connect() as c:
        found = c.execute(text(sql), {"t": tenant}).mappings().all()
    return [dict(r) for r in found]


def test_a_message_is_stored_recorded_and_queued(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, mailbox: Mailbox
) -> None:
    result = ingest(app_engine, store, mailbox.account, raw("ext-1"))
    assert result.outcome == "accepted"
    (message,) = rows(
        owner_engine,
        mailbox.account.tenant_id,
        "select * from inbound_messages where tenant_id = :t",
    )
    assert message["from_addr"] == "asha@example.test"
    assert message["from_name"] == "Asha Rao"
    assert message["subject"] == "Where is my refund?"
    assert message["state"] == "new"
    assert message["sha256"] == hashlib.sha256(MAIL).hexdigest()
    assert message["raw_ref"] == (
        f"raw/{mailbox.account.tenant_id}/{datetime.now(UTC):%Y/%m}/{message['sha256']}.eml"
    )
    assert store.get(str(message["raw_ref"])) == MAIL  # the raw file is exactly what arrived
    (job,) = rows(
        owner_engine, mailbox.account.tenant_id, "select * from jobs where tenant_id = :t"
    )
    assert (job["kind"], job["status"]) == ("preprocess", "pending")
    assert job["payload"] == {"message_id": str(result.message_id)}
    assert "refund" not in str(message["raw_ref"]) + str(
        job["payload"]
    )  # no mail text in the queue


def test_a_replay_changes_nothing(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, mailbox: Mailbox
) -> None:
    first = ingest(app_engine, store, mailbox.account, raw("ext-1"))
    again = ingest(app_engine, store, mailbox.account, raw("ext-1"))
    assert (again.outcome, again.message_id) == ("duplicate", first.message_id)
    tenant = mailbox.account.tenant_id
    assert (
        len(rows(owner_engine, tenant, "select 1 from inbound_messages where tenant_id = :t")) == 1
    )
    assert len(rows(owner_engine, tenant, "select 1 from jobs where tenant_id = :t")) == 1
    assert len(store.list_keys(f"raw/{tenant}/")) == 1


def test_a_replay_with_different_content_keeps_the_first_copy(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, mailbox: Mailbox
) -> None:
    first = ingest(app_engine, store, mailbox.account, raw("ext-1"))
    other = MAIL.replace(b"refund", b"parcel")
    again = ingest(app_engine, store, mailbox.account, raw("ext-1", other))
    assert (again.outcome, again.message_id) == ("duplicate", first.message_id)
    (message,) = rows(
        owner_engine,
        mailbox.account.tenant_id,
        "select subject from inbound_messages where tenant_id = :t",
    )
    assert message["subject"] == "Where is my refund?"


def test_the_same_mail_from_two_sources_is_two_messages_but_one_file(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, mailbox: Mailbox
) -> None:
    ingest(app_engine, store, mailbox.account, raw("ext-1"))
    ingest(app_engine, store, mailbox.account, raw("ext-2"))
    tenant = mailbox.account.tenant_id
    assert (
        len(rows(owner_engine, tenant, "select 1 from inbound_messages where tenant_id = :t")) == 2
    )
    assert len(store.list_keys(f"raw/{tenant}/")) == 1  # named by content


def test_mail_with_no_readable_sender_is_quarantined_not_queued(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, mailbox: Mailbox
) -> None:
    result = ingest(
        app_engine, store, mailbox.account, raw("junk-1", b"\x00\x01 not an email at all")
    )
    assert result.outcome == "quarantined"
    tenant = mailbox.account.tenant_id
    (message,) = rows(
        owner_engine, tenant, "select state, raw_ref from inbound_messages where tenant_id = :t"
    )
    assert message["state"] == "quarantined"
    assert store.exists(str(message["raw_ref"]))  # kept, so a person can look at it
    assert rows(owner_engine, tenant, "select 1 from jobs where tenant_id = :t") == []
    (event,) = rows(
        owner_engine,
        tenant,
        "select action, gate, result, detail from audit_events where tenant_id = :t",
    )
    assert (event["action"], event["gate"], event["result"]) == (
        "ingest.quarantined",
        "G1",
        "blocked",
    )


def test_an_oversize_message_is_refused_and_not_stored(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, mailbox: Mailbox
) -> None:
    with pytest.raises(TooLarge):
        ingest(app_engine, store, mailbox.account, raw("big", b"x" * (MAX_BYTES + 1)))
    tenant = mailbox.account.tenant_id
    assert rows(owner_engine, tenant, "select 1 from inbound_messages where tenant_id = :t") == []
    assert store.list_keys(f"raw/{tenant}/") == []


def test_a_crash_after_the_file_is_saved_loses_nothing(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, mailbox: Mailbox
) -> None:
    tenant = mailbox.account.tenant_id
    with (
        patch("zyrox.ingest.service.enqueue", side_effect=RuntimeError("crash")),
        pytest.raises(RuntimeError),
    ):
        ingest(app_engine, store, mailbox.account, raw("ext-1"))
    # The file was saved, but the message and job were not: they commit together or not at all.
    assert len(store.list_keys(f"raw/{tenant}/")) == 1
    assert rows(owner_engine, tenant, "select 1 from inbound_messages where tenant_id = :t") == []
    # The source retries, and now everything is there exactly once.
    assert ingest(app_engine, store, mailbox.account, raw("ext-1")).outcome == "accepted"
    assert (
        len(rows(owner_engine, tenant, "select 1 from inbound_messages where tenant_id = :t")) == 1
    )
    assert len(rows(owner_engine, tenant, "select 1 from jobs where tenant_id = :t")) == 1
    assert len(store.list_keys(f"raw/{tenant}/")) == 1


# ---- through the HTTP API -------------------------------------------------------------------


@pytest.fixture
def api(client: TestClient, store: ObjectStore) -> TestClient:
    app.dependency_overrides[get_store] = lambda: store
    return client


def post(
    api: TestClient, key: str | None, headers: dict[str, str] | None = None, **kwargs: Any
) -> httpx.Response:
    sent = {"Authorization": f"Bearer {key}"} if key else {}
    sent.update(headers or {})
    response: httpx.Response = api.post("/api/v1/messages", headers=sent, **kwargs)
    return response


JSON = {
    "external_id": "crm-1",
    "from": "Ravi <ravi@example.test>",
    "subject": "Hi",
    "body_text": "Hello",
}


def test_the_api_accepts_json_and_replays_return_the_same_id(
    api: TestClient, mailbox: Mailbox
) -> None:
    first = post(api, mailbox.key, json=JSON)
    assert first.status_code == 202
    assert first.json()["status"] == "accepted"
    again = post(api, mailbox.key, json=JSON)
    assert again.status_code == 202
    assert again.json() == {"message_id": first.json()["message_id"], "status": "duplicate"}


def test_the_api_accepts_a_raw_message_with_an_idempotency_key(
    api: TestClient, mailbox: Mailbox
) -> None:
    headers = {"Content-Type": "message/rfc822", "Idempotency-Key": "abc-1"}
    first = post(api, mailbox.key, content=MAIL, headers=headers)
    again = post(api, mailbox.key, content=MAIL, headers=headers)
    assert first.json()["status"] == "accepted"
    assert again.json()["message_id"] == first.json()["message_id"]


def test_a_raw_message_without_a_key_is_identified_by_its_content(
    api: TestClient, mailbox: Mailbox
) -> None:
    headers = {"Content-Type": "message/rfc822"}
    first = post(api, mailbox.key, content=MAIL, headers=headers)
    again = post(api, mailbox.key, content=MAIL, headers=headers)
    assert again.json() == {"message_id": first.json()["message_id"], "status": "duplicate"}


@pytest.mark.parametrize("key", [None, "", "zyx_wrong", "not-even-a-key"])
def test_a_missing_or_wrong_key_is_refused(
    api: TestClient, mailbox: Mailbox, key: str | None
) -> None:
    refused = post(api, key, json=JSON)
    assert refused.status_code == 401
    assert mailbox.key not in refused.text


def test_a_paused_mailbox_is_refused(
    api: TestClient, mailbox: Mailbox, owner_engine: Engine
) -> None:
    with owner_engine.begin() as c:
        c.execute(
            text("update channel_accounts set status = 'paused' where id = :i"),
            {"i": mailbox.account.id},
        )
    assert post(api, mailbox.key, json=JSON).status_code == 403


def test_a_key_only_reaches_its_own_tenant(
    api: TestClient,
    mailbox: Mailbox,
    make_person: Callable[..., Person],
    app_engine: Engine,
    owner_engine: Engine,
) -> None:
    other_tenant = make_person().tenant_id
    other_id, other_key = rest.create_account(app_engine, other_tenant, "other@acme.test")
    try:
        sent = post(api, other_key, json=JSON)
        message_id = sent.json()["message_id"]
        with owner_engine.connect() as c:
            owner = c.execute(
                text("select tenant_id from inbound_messages where id = :i"), {"i": message_id}
            ).scalar_one()
        assert owner == other_tenant
        # the same external_id in the other tenant is a different message, not a duplicate
        mine = post(api, mailbox.key, json=JSON)
        assert mine.json()["status"] == "accepted"
    finally:
        with owner_engine.begin() as c:
            for table in ("jobs", "inbound_messages", "channel_accounts"):
                c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": other_tenant})  # noqa: S608
    assert other_id


def test_the_api_rejects_bad_input_without_echoing_it(api: TestClient, mailbox: Mailbox) -> None:
    bad = post(api, mailbox.key, json={**JSON, "subject": "line one\r\nBcc: attacker@example.test"})
    assert bad.status_code == 422
    assert "attacker" not in bad.text
    assert (
        post(api, mailbox.key, content=b"hello", headers={"Content-Type": "text/plain"}).status_code
        == 415
    )
    assert post(api, mailbox.key, json={"external_id": ""}).status_code == 422


def test_the_api_refuses_a_body_over_25_mb_without_storing_it(
    api: TestClient, mailbox: Mailbox, owner_engine: Engine, store: ObjectStore
) -> None:
    too_big = b"From: a@example.test\r\n\r\n" + b"x" * MAX_BYTES
    refused = post(api, mailbox.key, content=too_big, headers={"Content-Type": "message/rfc822"})
    assert refused.status_code == 413
    tenant = mailbox.account.tenant_id
    assert rows(owner_engine, tenant, "select 1 from inbound_messages where tenant_id = :t") == []
    assert store.list_keys(f"raw/{tenant}/") == []


def test_the_key_is_stored_only_as_a_hash(mailbox: Mailbox, owner_engine: Engine) -> None:
    found = rows(
        owner_engine,
        mailbox.account.tenant_id,
        "select api_key_hash from channel_accounts where tenant_id = :t",
    )
    assert found == [{"api_key_hash": rest.hash_key(mailbox.key)}]
    assert mailbox.key not in str(found)
