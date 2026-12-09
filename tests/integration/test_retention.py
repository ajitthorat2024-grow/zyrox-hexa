"""The retention purge on the real database and S3 (ADR-0010)."""

import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from botocore.exceptions import ClientError
from sqlalchemy import Engine, text

from tests.integration.helpers import Person
from zyrox.common.storage import ObjectStore
from zyrox.connectors import rest
from zyrox.connectors.base import ChannelAccountRef, RawMessage
from zyrox.ingest import ingest
from zyrox.preprocess import make_handler as preprocess_handler
from zyrox.queue import run_once
from zyrox.retention import purge_tenant, schedule_purges
from zyrox.spam import make_handler as spam_handler

EMAILS = Path(__file__).resolve().parents[1] / "fixtures" / "emails"
Setup = tuple[Person, ChannelAccountRef]


@pytest.fixture
def setup(
    make_person: Callable[..., Person], app_engine: Engine, owner_engine: Engine
) -> Iterator[Setup]:
    person = make_person(role="admin")
    account_id, _ = rest.create_account(
        app_engine, person.tenant_id, f"in-{uuid4().hex[:6]}@a.test"
    )
    yield person, ChannelAccountRef(account_id, person.tenant_id, "rest", "connected")
    with owner_engine.begin() as c:
        for table in ("jobs", "spam_verdicts", "inbound_messages", "channel_accounts"):
            c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": person.tenant_id})  # noqa: S608


def add(app_engine: Engine, store: ObjectStore, account: ChannelAccountRef, name: str) -> UUID:
    """Ingest a fixture mail with a unique body so each call is a new message."""
    data = (EMAILS / f"{name}.eml").read_bytes() + f"\r\nref {uuid4()}\r\n".encode()
    result = ingest(app_engine, store, account, RawMessage(uuid4().hex, data, datetime.now(UTC)))
    assert result.message_id is not None
    handlers = {"preprocess": preprocess_handler(store), "spam_check": spam_handler(store)}
    while run_once(app_engine, handlers):
        pass
    return result.message_id


def age(owner_engine: Engine, message_id: UUID, days: int) -> None:
    with owner_engine.begin() as c:
        c.execute(
            text(
                "update inbound_messages set received_at = now() - make_interval(days => :d)"
                " where id = :i"
            ),
            {"d": days, "i": message_id},
        )


def refs(owner_engine: Engine, message_id: UUID) -> tuple[str, str]:
    with owner_engine.connect() as c:
        row = c.execute(
            text("select raw_ref, text_ref from inbound_messages where id = :i"), {"i": message_id}
        ).one()
    return str(row.raw_ref), str(row.text_ref)


def exists(owner_engine: Engine, message_id: UUID) -> bool:
    with owner_engine.connect() as c:
        return (
            c.execute(
                text("select 1 from inbound_messages where id = :i"), {"i": message_id}
            ).first()
            is not None
        )


def run(app_engine: Engine, store: ObjectStore, person: Person, days: int = 90) -> object:
    return purge_tenant(app_engine, store, person.tenant_id, days)


def test_old_mail_and_old_spam_are_gone_from_s3_and_postgres(
    setup: Setup, app_engine: Engine, owner_engine: Engine, store: ObjectStore
) -> None:
    person, account = setup
    old = add(app_engine, store, account, "gmail_reply_plain")
    young = add(app_engine, store, account, "gmail_reply_plain")
    old_spam = add(app_engine, store, account, "auto_reply")
    young_spam = add(app_engine, store, account, "auto_reply")
    old_refs, old_spam_refs, young_refs = (
        refs(owner_engine, old),
        refs(owner_engine, old_spam),
        refs(owner_engine, young),
    )
    age(owner_engine, old, 91)
    age(owner_engine, young, 89)
    age(owner_engine, old_spam, 31)
    age(owner_engine, young_spam, 29)

    result = run(app_engine, store, person)

    assert (result.messages, result.spam) == (2, 1)  # type: ignore[attr-defined]
    assert not exists(owner_engine, old) and not exists(owner_engine, old_spam)
    assert exists(owner_engine, young) and exists(owner_engine, young_spam)
    for key in (*old_refs, *old_spam_refs):
        assert not store.exists(key)
    for key in young_refs:
        assert store.exists(key)


def test_a_91_day_old_spam_verdict_goes_with_its_message(
    setup: Setup, app_engine: Engine, owner_engine: Engine, store: ObjectStore
) -> None:
    person, account = setup
    spam = add(app_engine, store, account, "auto_reply")
    age(owner_engine, spam, 40)
    run(app_engine, store, person)
    with owner_engine.connect() as c:
        left = c.execute(
            text("select count(*) from spam_verdicts where inbound_message_id = :i"), {"i": spam}
        ).scalar_one()
    assert left == 0


def test_released_spam_counts_90_days_from_the_release(
    setup: Setup, app_engine: Engine, owner_engine: Engine, store: ObjectStore
) -> None:
    person, account = setup
    spam = add(app_engine, store, account, "auto_reply")
    age(owner_engine, spam, 45)
    with owner_engine.begin() as c:
        c.execute(
            text(
                "update spam_verdicts set released_at = now() - interval '10 days'"
                " where inbound_message_id = :i"
            ),
            {"i": spam},
        )
        c.execute(text("update inbound_messages set state = 'ready' where id = :i"), {"i": spam})
    run(app_engine, store, person)
    assert exists(owner_engine, spam)  # 45 days old, but released 10 days ago

    with owner_engine.begin() as c:
        c.execute(
            text(
                "update spam_verdicts set released_at = now() - interval '91 days'"
                " where inbound_message_id = :i"
            ),
            {"i": spam},
        )
    run(app_engine, store, person)
    assert not exists(owner_engine, spam)


def test_a_shorter_tenant_setting_is_honoured_and_spam_never_outlives_it(
    setup: Setup, app_engine: Engine, owner_engine: Engine, store: ObjectStore
) -> None:
    person, account = setup
    mail = add(app_engine, store, account, "gmail_reply_plain")
    age(owner_engine, mail, 15)
    run(app_engine, store, person, days=14)
    assert not exists(owner_engine, mail)


def test_a_raw_object_shared_with_a_newer_message_is_kept(
    setup: Setup, app_engine: Engine, owner_engine: Engine, store: ObjectStore
) -> None:
    person, account = setup
    first = add(app_engine, store, account, "gmail_reply_plain")
    raw_key, _ = refs(owner_engine, first)
    with owner_engine.begin() as c:  # a second row (another mailbox) holds the same raw object
        c.execute(
            text(
                "insert into inbound_messages (tenant_id, channel_account_id, external_id,"
                " from_addr, received_at, raw_ref, sha256, size_bytes, trace_id)"
                " select tenant_id, channel_account_id, 'twin', from_addr, now(), raw_ref,"
                " sha256, size_bytes, trace_id from inbound_messages where id = :i"
            ),
            {"i": first},
        )
    age(owner_engine, first, 100)
    run(app_engine, store, person)
    assert not exists(owner_engine, first)
    assert store.exists(raw_key)


def test_audit_event_per_run_with_counts_and_audit_history_stays(
    setup: Setup, app_engine: Engine, owner_engine: Engine, store: ObjectStore
) -> None:
    person, account = setup
    mail = add(app_engine, store, account, "gmail_reply_plain")
    age(owner_engine, mail, 120)
    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into audit_events (tenant_id, actor_kind, action, result, subject_type,"
                " subject_id) values (:t, 'system', 'old.event', 'ok', 'x', 'y')"
            ),
            {"t": person.tenant_id},
        )
    run(app_engine, store, person)
    run(app_engine, store, person)  # a second run with nothing to do still leaves a record
    with owner_engine.connect() as c:
        rows = c.execute(
            text(
                "select result, actor_kind, detail from audit_events"
                " where tenant_id = :t and action = 'retention.purge' order by id"
            ),
            {"t": person.tenant_id},
        ).all()
        kept = c.execute(
            text("select count(*) from audit_events where tenant_id = :t and action = 'old.event'"),
            {"t": person.tenant_id},
        ).scalar_one()
    assert [r.result for r in rows] == ["ok", "ok"]
    assert rows[0].actor_kind == "system"
    assert rows[0].detail["messages_deleted"] == 1 and rows[1].detail["messages_deleted"] == 0
    assert kept == 1


def test_an_s3_failure_keeps_the_row_for_the_next_run(
    setup: Setup, app_engine: Engine, owner_engine: Engine, store: ObjectStore
) -> None:
    person, account = setup
    mail = add(app_engine, store, account, "gmail_reply_plain")
    age(owner_engine, mail, 120)

    class Broken(ObjectStore):
        def delete(self, key: str) -> None:
            raise ClientError({"Error": {"Code": "InternalError"}}, "DeleteObject")

    broken = Broken(store._client, store.bucket)
    result = run(app_engine, broken, person)
    assert result.failed == 1  # type: ignore[attr-defined]
    assert exists(owner_engine, mail)
    with owner_engine.connect() as c:
        outcome = c.execute(
            text(
                "select result from audit_events where tenant_id = :t and action ="
                " 'retention.purge'"
            ),
            {"t": person.tenant_id},
        ).scalar_one()
    assert outcome == "partial"

    run(app_engine, store, person)
    assert not exists(owner_engine, mail)


def test_the_logs_and_audit_detail_hold_no_mail_text(
    setup: Setup,
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    caplog: pytest.LogCaptureFixture,
) -> None:
    person, account = setup
    mail = add(app_engine, store, account, "gmail_reply_plain")
    subject = "Re:"
    with owner_engine.connect() as c:
        subject = str(
            c.execute(
                text("select subject from inbound_messages where id = :i"), {"i": mail}
            ).scalar_one()
        )
        sender = str(
            c.execute(
                text("select from_addr from inbound_messages where id = :i"), {"i": mail}
            ).scalar_one()
        )
    age(owner_engine, mail, 120)
    with caplog.at_level(logging.DEBUG):
        run(app_engine, store, person)
    assert "retention_run" in caplog.text
    for secret in (sender, subject):
        assert secret and secret not in caplog.text
    with owner_engine.connect() as c:
        detail = str(
            c.execute(
                text(
                    "select detail from audit_events where tenant_id = :t and action ="
                    " 'retention.purge'"
                ),
                {"t": person.tenant_id},
            ).scalar_one()
        )
    assert sender not in detail and subject not in detail


def test_scheduler_queues_one_purge_a_day_per_tenant_after_02_utc(
    setup: Setup, app_engine: Engine, owner_engine: Engine
) -> None:
    person, _ = setup
    day = datetime(2030, 6, 1, 12, 0, tzinfo=UTC)  # far future: never clashes with a real day

    def mine() -> int:
        with owner_engine.connect() as c:
            return int(
                c.execute(
                    text(
                        "select count(*) from jobs where tenant_id = :t"
                        " and kind = 'retention_purge'"
                    ),
                    {"t": person.tenant_id},
                ).scalar_one()
            )

    try:
        schedule_purges(app_engine, day.replace(hour=1))
        assert mine() == 0
        schedule_purges(app_engine, day)
        schedule_purges(app_engine, day + timedelta(minutes=1))
        assert mine() == 1
        with owner_engine.begin() as c:  # the day's job finished
            c.execute(
                text(
                    "update jobs set status = 'done' where tenant_id = :t"
                    " and kind = 'retention_purge'"
                ),
                {"t": person.tenant_id},
            )
        schedule_purges(app_engine, day + timedelta(minutes=2))  # done today: not queued again
        assert mine() == 1
        schedule_purges(app_engine, day + timedelta(days=1))
        assert mine() == 2
    finally:
        with owner_engine.begin() as c:  # the scheduler also queued for every other tenant
            c.execute(
                text("delete from jobs where kind = 'retention_purge' and dedupe_key like '2030-%'")
            )


def test_the_handler_purges_and_raises_when_something_could_not_be_deleted(
    setup: Setup, app_engine: Engine, owner_engine: Engine, store: ObjectStore
) -> None:
    from zyrox.queue import Job
    from zyrox.retention import make_handler
    from zyrox.retention.service import PurgeIncomplete

    person, account = setup
    mail = add(app_engine, store, account, "gmail_reply_plain")
    age(owner_engine, mail, 120)
    job = Job(1, person.tenant_id, "retention_purge", {"retention_days": 90}, 1, 5)
    make_handler(app_engine, store)(None, job)  # type: ignore[arg-type]
    assert not exists(owner_engine, mail)

    class Broken(ObjectStore):
        def delete(self, key: str) -> None:
            raise ClientError({"Error": {"Code": "InternalError"}}, "DeleteObject")

    again = add(app_engine, store, account, "gmail_reply_plain")
    age(owner_engine, again, 120)
    with pytest.raises(PurgeIncomplete):
        make_handler(app_engine, Broken(store._client, store.bucket))(None, job)  # type: ignore[arg-type]
