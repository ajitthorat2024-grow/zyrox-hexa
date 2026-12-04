"""Preprocessing as a queue job on the real database and S3 (ADR-0006)."""

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from tests.integration.helpers import Person
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.connectors import rest
from zyrox.connectors.base import ChannelAccountRef, RawMessage
from zyrox.ingest import ingest
from zyrox.preprocess import make_handler
from zyrox.queue import Job, PermanentError, run_once

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "emails" / "gmail_reply_plain.eml"


@pytest.fixture
def account(
    make_person: Callable[..., Person], app_engine: Engine, owner_engine: Engine
) -> Iterator[ChannelAccountRef]:
    tenant = make_person().tenant_id
    account_id, _key = rest.create_account(app_engine, tenant, f"in-{uuid4().hex[:6]}@acme.test")
    yield ChannelAccountRef(account_id, tenant, "rest", "connected")
    with owner_engine.begin() as c:
        for table in ("jobs", "inbound_messages", "channel_accounts"):
            c.execute(
                text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                {"t": tenant},
            )


def _message(owner_engine: Engine, message_id: UUID) -> dict[str, object]:
    with owner_engine.connect() as c:
        row = (
            c.execute(text("select * from inbound_messages where id = :i"), {"i": message_id})
            .mappings()
            .one()
        )
    return dict(row)


def _jobs(owner_engine: Engine, tenant: UUID, kind: str) -> list[dict[str, object]]:
    with owner_engine.connect() as c:
        found = (
            c.execute(
                text("select * from jobs where tenant_id = :t and kind = :k"),
                {"t": tenant, "k": kind},
            )
            .mappings()
            .all()
        )
    return [dict(r) for r in found]


def _ingest_fixture(app_engine: Engine, store: ObjectStore, account: ChannelAccountRef) -> UUID:
    result = ingest(
        app_engine, store, account, RawMessage("ext-1", FIXTURE.read_bytes(), datetime.now(UTC))
    )
    assert result.message_id is not None
    return result.message_id


def test_a_queued_message_is_preprocessed(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, account: ChannelAccountRef
) -> None:
    message_id = _ingest_fixture(app_engine, store, account)
    assert run_once(app_engine, {"preprocess": make_handler(store)}) >= 1
    row = _message(owner_engine, message_id)
    assert row["state"] == "preprocessed"
    assert row["language"] == "en"
    assert str(row["thread_key"]).startswith("mid:")
    assert row["has_attachments"] is False
    assert row["auth_results"] == {}
    document = json.loads(store.get(str(row["text_ref"])))
    assert "no refund" in document["reply"]
    assert "We have started" in document["quoted"]
    assert str(row["text_ref"]).startswith(f"text/{account.tenant_id}/")
    (job,) = _jobs(owner_engine, account.tenant_id, "spam_check")
    assert job["payload"] == {"message_id": str(message_id)}


def test_no_mail_text_reaches_postgres(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, account: ChannelAccountRef
) -> None:
    message_id = _ingest_fixture(app_engine, store, account)
    run_once(app_engine, {"preprocess": make_handler(store)})
    stored = str(_message(owner_engine, message_id)) + str(
        _jobs(owner_engine, account.tenant_id, "spam_check")
    )
    assert "refund" not in stored.replace("Where is my refund?", "")
    assert "88213" not in stored


def _job(account: ChannelAccountRef, message_id: UUID) -> Job:
    return Job(
        id=1,
        tenant_id=account.tenant_id,
        kind="preprocess",
        payload={"message_id": str(message_id)},
        attempts=1,
        max_attempts=5,
    )


def test_running_twice_changes_nothing(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, account: ChannelAccountRef
) -> None:
    message_id = _ingest_fixture(app_engine, store, account)
    handler = make_handler(store)
    run_once(app_engine, {"preprocess": handler})
    first = _message(owner_engine, message_id)
    with tenant_session(app_engine, account.tenant_id) as session:
        handler(session, _job(account, message_id))
    assert _message(owner_engine, message_id)["text_ref"] == first["text_ref"]
    assert len(_jobs(owner_engine, account.tenant_id, "spam_check")) == 1


def test_a_missing_message_is_a_permanent_failure(
    app_engine: Engine, store: ObjectStore, account: ChannelAccountRef
) -> None:
    with tenant_session(app_engine, account.tenant_id) as session, pytest.raises(PermanentError):
        make_handler(store)(session, _job(account, uuid4()))
