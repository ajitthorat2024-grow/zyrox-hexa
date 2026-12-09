"""The IMAP connector against a real IMAP server (GreenMail in docker-compose), ADR-0008."""

import imaplib
import logging
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from tests.integration.conftest import IMAP_PASSWORD, IMAP_USER
from tests.integration.helpers import Person
from zyrox.common.storage import ObjectStore
from zyrox.connectors import imap, sync
from zyrox.ingest import ingest as real_ingest
from zyrox.queue import PermanentError, run_once


def mail(n: int, body: str = "Please help") -> bytes:
    return (
        f"From: Asha Rao <asha{n}@example.test>\r\nTo: support@zyrox.test\r\n"
        f"Subject: Message {n}\r\nMessage-ID: <imap-{n}-{uuid4().hex[:6]}@example.test>\r\n"
        f"Date: {datetime.now(UTC):%a, %d %b %Y %H:%M:%S +0000}\r\n\r\n{body} {n}\r\n"
    ).encode()


class Box:
    """One folder on the test server, and one registered mailbox that reads it."""

    def __init__(
        self, server: tuple[str, int], engine: Engine, owner: Engine, tenant: UUID, folder: str
    ) -> None:
        self.server, self.engine, self.owner = server, engine, owner
        self.tenant, self.folder = tenant, folder
        self.client = imaplib.IMAP4(*server, timeout=10)
        self.client.login(IMAP_USER, IMAP_PASSWORD)
        self.client.create(folder)
        self.account = imap.create_account(
            engine,
            tenant,
            f"{folder}@zyrox.test",
            host=server[0],
            port=server[1],
            username=IMAP_USER,
            secret_ref="env:IMAP_TEST_PASSWORD",  # noqa: S106  (a path, not a password)
            folder=folder,
            tls="none",
        )

    def put(self, *numbers: int, data: bytes | None = None) -> None:
        for n in numbers:
            self.client.append(f'"{self.folder}"', None, None, data or mail(n))

    def renumber(self) -> None:
        """Make the server report a different UIDVALIDITY for this mailbox.

        Deleting a folder crashes the test server's session when another client had it open, so
        the mailbox is pointed at a fresh folder instead. To the connector that is the same thing:
        the same bookmark, a different UIDVALIDITY.
        """
        time.sleep(1.1)  # the server derives UIDVALIDITY from the clock, in seconds
        self.folder = f"{self.folder}-renumbered"
        self.client.create(f'"{self.folder}"')
        with self.owner.begin() as c:
            c.execute(
                text(
                    "update channel_accounts set config = jsonb_set(config, '{folder}',"
                    " to_jsonb(cast(:f as text))) where id = :a"
                ),
                {"f": self.folder, "a": self.account},
            )

    def sync(self, store: ObjectStore) -> sync.SyncResult:
        return sync.sync_once(self.engine, store, self.tenant, self.account)

    def cursor(self) -> str | None:
        with self.owner.connect() as c:
            value = c.execute(
                text("select cursor_value from sync_cursors where channel_account_id = :a"),
                {"a": self.account},
            ).scalar()
        return None if value is None else str(value)


@pytest.fixture(autouse=True)
def password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAP_TEST_PASSWORD", IMAP_PASSWORD)


@pytest.fixture
def box(
    imap_server: tuple[str, int],
    make_person: Callable[..., Person],
    app_engine: Engine,
    owner_engine: Engine,
) -> Iterator[Box]:
    person = make_person()
    folder = f"t-{uuid4().hex[:8]}"
    box = Box(imap_server, app_engine, owner_engine, person.tenant_id, folder)
    yield box
    try:
        box.client.logout()
    finally:
        with owner_engine.begin() as c:
            for table in ("jobs", "inbound_messages", "sync_cursors", "channel_accounts"):
                c.execute(
                    text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                    {"t": person.tenant_id},
                )


def stored(owner_engine: Engine, box: Box) -> list[str]:
    with owner_engine.connect() as c:
        rows = c.execute(
            text("select external_id from inbound_messages where tenant_id = :t order by 1"),
            {"t": box.tenant},
        )
        return [r[0] for r in rows]


def test_new_mail_is_stored_queued_and_the_bookmark_moves(
    box: Box, store: ObjectStore, owner_engine: Engine
) -> None:
    box.put(1, 2)
    result = box.sync(store)
    assert (result.stored, result.already_held, result.more) == (2, 0, False)
    ids = stored(owner_engine, box)
    assert len(ids) == 2
    validity, next_uid = imap.parse_cursor(box.cursor()) or (0, 0)
    assert ids == sorted(f"{validity}:{u}" for u in (1, 2))
    assert next_uid == 3
    with owner_engine.connect() as c:
        kinds = (
            c.execute(text("select kind from jobs where tenant_id = :t"), {"t": box.tenant})
            .scalars()
            .all()
        )
        status = c.execute(
            text("select status, last_error from channel_accounts where id = :a"),
            {"a": box.account},
        ).one()
    assert kinds == ["preprocess", "preprocess"]
    assert tuple(status) == ("connected", None)


def test_a_second_check_finds_only_new_mail(
    box: Box, store: ObjectStore, owner_engine: Engine
) -> None:
    box.put(1)
    box.sync(store)
    assert box.sync(store).stored == 0
    box.put(2)
    assert box.sync(store).stored == 1
    assert len(stored(owner_engine, box)) == 2


def test_the_mailbox_is_left_untouched(box: Box, store: ObjectStore) -> None:
    box.put(1)
    box.sync(store)
    box.client.select(f'"{box.folder}"', readonly=True)
    _, data = box.client.uid("SEARCH", "UNSEEN")
    assert data[0].split() == [b"1"]  # reading did not mark it as read


def test_the_bookmark_moves_only_after_the_message_is_saved(
    box: Box, store: ObjectStore, owner_engine: Engine
) -> None:
    box.put(1, 2, 3)
    calls = {"n": 0}

    def flaky(*args, **kwargs):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("storage went away")
        return real_ingest(*args, **kwargs)

    with patch.object(sync, "ingest", flaky), pytest.raises(RuntimeError):
        box.sync(store)
    _, next_uid = imap.parse_cursor(box.cursor()) or (0, 0)
    assert next_uid == 2  # message 1 is saved and passed; message 2 is not
    assert len(stored(owner_engine, box)) == 1
    with owner_engine.connect() as c:
        error = c.execute(
            text("select last_error, status from channel_accounts where id = :a"),
            {"a": box.account},
        ).one()
    assert tuple(error) == ("RuntimeError", "pending")  # a passing problem, still retried

    result = box.sync(store)  # the next check picks up where it stopped
    assert result.stored == 2
    assert len(stored(owner_engine, box)) == 3


def test_a_changed_uidvalidity_resyncs_without_duplicates(
    box: Box, store: ObjectStore, owner_engine: Engine
) -> None:
    keep = mail(1)
    box.put(1, data=keep)
    box.sync(store)
    old_validity = (imap.parse_cursor(box.cursor()) or (0, 0))[0]

    box.renumber()  # the server now reports a different UIDVALIDITY
    box.put(1, data=keep)  # the same mail again, under a new UID
    box.put(2)  # and one new mail
    result = box.sync(store)
    new_validity = (imap.parse_cursor(box.cursor()) or (0, 0))[0]
    assert new_validity != old_validity
    assert (result.stored, result.already_held) == (1, 1)
    assert len(stored(owner_engine, box)) == 2  # not three


def test_a_big_mailbox_is_read_in_batches(
    box: Box, store: ObjectStore, owner_engine: Engine
) -> None:
    box.put(1, 2, 3)
    with patch.object(imap, "BATCH", 2):
        first = box.sync(store)
        assert (first.stored, first.more) == (2, True)
        second = box.sync(store)
        assert (second.stored, second.more) == (1, False)
    assert len(stored(owner_engine, box)) == 3


def test_a_huge_message_is_skipped_but_the_bookmark_passes_it(
    box: Box, store: ObjectStore, owner_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    box.put(1, 2)
    with patch.object(imap, "MAX_BYTES", 5), caplog.at_level(logging.WARNING, logger="zyrox.imap"):
        result = box.sync(store)
    assert (result.stored, result.too_large) == (0, 2)
    assert imap.parse_cursor(box.cursor())[1] == 3  # type: ignore[index]
    # Not silent: one audit event per skipped message, with ids and sizes only
    with owner_engine.connect() as c:
        events = c.execute(
            text(
                "select actor_kind, result, subject_type, subject_id, detail from audit_events"
                " where tenant_id = :t and action = 'ingest.skipped_too_large' order by id"
            ),
            {"t": box.tenant},
        ).all()
    assert [(e.actor_kind, e.result, e.subject_type) for e in events] == [
        ("system", "skipped", "channel_account")
    ] * 2
    assert {e.subject_id for e in events} == {str(box.account)}
    assert [e.detail["uid"] for e in events] == [1, 2]
    assert all(e.detail["limit_bytes"] == 5 and e.detail["size_bytes"] > 5 for e in events)
    assert not any("example.test" in str(e.detail) for e in events)  # nothing from the mail
    assert any(
        "imap_message_too_large" in r.getMessage() and r.levelno == logging.WARNING
        for r in caplog.records
    )


def test_a_wrong_password_marks_the_mailbox_and_is_not_retried(
    box: Box, store: ObjectStore, owner_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IMAP_TEST_PASSWORD", "wrong")
    box.put(1)
    with pytest.raises(PermanentError):
        box.sync(store)
    with owner_engine.connect() as c:
        row = c.execute(
            text("select status, last_error from channel_accounts where id = :a"),
            {"a": box.account},
        ).one()
        due = c.execute(text("select count(*) from sync_accounts_due('smtp_imap')")).scalar_one()
    assert tuple(row) == ("error", "ImapAuthError")
    with owner_engine.connect() as c:
        ids = c.execute(text("select id from sync_accounts_due('smtp_imap')")).scalars().all()
    assert box.account not in ids  # no more tries until a person fixes it
    assert due >= 0


def test_the_scheduler_queues_one_check_per_mailbox_and_the_job_runs(
    box: Box, store: ObjectStore, app_engine: Engine, owner_engine: Engine
) -> None:
    box.put(1)
    assert sync.schedule_due(app_engine) >= 1
    assert sync.schedule_due(app_engine) == 0  # still waiting: not doubled
    handlers = {"imap_sync": sync.make_handler(app_engine, store)}
    assert run_once(app_engine, handlers) >= 1
    assert len(stored(owner_engine, box)) == 1
    with owner_engine.connect() as c:
        status = c.execute(
            text("select status from jobs where tenant_id = :t and kind = 'imap_sync'"),
            {"t": box.tenant},
        ).scalar_one()
    assert status == "done"


def test_another_tenant_cannot_use_this_mailbox(
    box: Box, store: ObjectStore, make_person: Callable[..., Person]
) -> None:
    outsider = make_person().tenant_id
    with pytest.raises(PermanentError):
        sync.sync_once(box.engine, store, outsider, box.account)
