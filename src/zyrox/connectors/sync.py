"""Check IMAP mailboxes: fetch, save through ingestion, then move the bookmark (ADR-0008).

The bookmark moves only after a message is safely stored, one message at a time. A crash or an
error leaves it behind the unsaved mail, so that mail is fetched again next time, and ingestion
makes a second copy impossible (`external_id` is `UIDVALIDITY:UID`). After a reset (first check, or
the server renumbered the folder) mail already held is recognised by content and not stored twice.
"""

import dataclasses
import hashlib
import logging
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine, text

from zyrox.common.audit import record_system_event
from zyrox.common.db import tenant_session
from zyrox.common.secrets import SecretUnavailable, resolve
from zyrox.common.storage import ObjectStore
from zyrox.connectors import imap
from zyrox.connectors.base import ChannelAccountRef
from zyrox.ingest import TooLarge, ingest
from zyrox.queue import Handler, Job, PermanentError, enqueue

log = logging.getLogger("zyrox.imap")

MAX_BATCHES_PER_JOB = 20  # about 1,000 messages; the next check continues


@dataclass(frozen=True)
class SyncResult:
    stored: int = 0
    already_held: int = 0
    too_large: int = 0
    more: bool = False


def _load(
    engine: Engine, tenant_id: UUID, account_id: UUID
) -> tuple[ChannelAccountRef, dict, str | None, str | None, str | None]:  # type: ignore[type-arg]
    with tenant_session(engine, tenant_id) as session:
        row = session.execute(
            text(
                "select a.id, a.tenant_id, a.type, a.status, a.config, a.secret_ref,"
                " c.cursor_value from channel_accounts a"
                " left join sync_cursors c on c.channel_account_id = a.id where a.id = :id"
            ),
            {"id": account_id},
        ).one_or_none()
    if row is None or row.type != "smtp_imap":
        raise PermanentError("the mailbox no longer exists")
    ref = ChannelAccountRef(row.id, row.tenant_id, row.type, row.status)
    return ref, row.config, row.secret_ref, row.cursor_value, row.status


def _save_cursor(engine: Engine, account: ChannelAccountRef, value: str) -> None:
    with tenant_session(engine, account.tenant_id) as session:
        session.execute(
            text(
                "insert into sync_cursors (channel_account_id, tenant_id, cursor_value)"
                " values (:a, :t, :v) on conflict (channel_account_id)"
                " do update set cursor_value = :v, updated_at = now()"
            ),
            {"a": account.id, "t": account.tenant_id, "v": value},
        )


def _set_status(
    engine: Engine, account: ChannelAccountRef, status: str | None, error: str | None
) -> None:
    """`status` None leaves it alone (a passing problem); `error` is a class name, never text."""
    with tenant_session(engine, account.tenant_id) as session:
        session.execute(
            text(
                "update channel_accounts set status = coalesce(:s, status), last_error = :e,"
                " updated_at = now() where id = :id"
            ),
            {"s": status, "e": error, "id": account.id},
        )


def skipped_too_large(
    engine: Engine,
    account: ChannelAccountRef,
    channel: str,
    size: int | None,
    limit: int,
    **ids: int | str,
) -> None:
    """A message we must not take in is never silent: a warning in the log and an audit event.

    Only ids and the size are recorded, never anything from the message.
    """
    log.warning(
        "%s_message_too_large account=%s ids=%s size=%s limit=%s",
        channel, account.id, ids, size, limit,
    )  # fmt: skip
    with tenant_session(engine, account.tenant_id) as session:
        record_system_event(
            session,
            account.tenant_id,
            "ingest.skipped_too_large",
            "skipped",
            "channel_account",
            str(account.id),
            {"channel": channel, "size_bytes": size, "limit_bytes": limit, **ids},
        )


def _held(engine: Engine, account: ChannelAccountRef, data: bytes) -> bool:
    with tenant_session(engine, account.tenant_id) as session:
        found = session.execute(
            text("select 1 from inbound_messages where channel_account_id = :a and sha256 = :s"),
            {"a": account.id, "s": hashlib.sha256(data).hexdigest()},
        ).first()
    return found is not None


def sync_once(engine: Engine, store: ObjectStore, tenant_id: UUID, account_id: UUID) -> SyncResult:
    """One batch. Raises on a problem, after recording it on the mailbox."""
    account, raw_config, secret_ref, cursor, _ = _load(engine, tenant_id, account_id)
    if account.status == "paused":
        return SyncResult()
    try:
        config = imap.ImapConfig.from_json(raw_config)
        fetched = imap.fetch(config, resolve(secret_ref), cursor)
    except (imap.ImapAuthError, imap.ImapConfigError, SecretUnavailable) as error:
        _set_status(engine, account, "error", type(error).__name__)
        raise PermanentError(type(error).__name__) from None
    except Exception as error:
        _set_status(engine, account, None, type(error).__name__)  # passing: the job retries
        raise

    stored = held = large = 0
    try:
        for item in fetched.items:
            if item.message is None:
                large += 1
                skipped_too_large(
                    engine, account, "imap", item.size, imap.MAX_BYTES,
                    uidvalidity=fetched.uidvalidity, uid=item.uid,
                )  # fmt: skip
            elif fetched.reset and _held(engine, account, item.message.data):
                held += 1
            else:
                message = dataclasses.replace(
                    item.message, external_id=f"{fetched.uidvalidity}:{item.uid}"
                )
                try:
                    ingest(engine, store, account, message)
                    stored += 1
                except TooLarge:
                    large += 1
                    skipped_too_large(
                        engine, account, "imap", len(item.message.data), imap.MAX_BYTES,
                        uidvalidity=fetched.uidvalidity, uid=item.uid,
                    )  # fmt: skip
            _save_cursor(engine, account, imap.make_cursor(fetched.uidvalidity, item.uid + 1))
        if not fetched.items and fetched.reset:
            _save_cursor(engine, account, imap.make_cursor(fetched.uidvalidity, fetched.start_uid))
    except Exception as error:
        _set_status(engine, account, None, type(error).__name__)
        raise
    _set_status(engine, account, "connected", None)
    log.info(
        "imap_synced account=%s stored=%s held=%s too_large=%s reset=%s",
        account.id, stored, held, large, fetched.reset,
    )  # fmt: skip
    return SyncResult(stored, held, large, fetched.more)


def make_handler(engine: Engine, store: ObjectStore) -> Handler:
    def handle(_session: object, job: Job) -> None:
        account_id = UUID(str(job.payload["channel_account_id"]))
        for _ in range(MAX_BATCHES_PER_JOB):
            if not sync_once(engine, store, job.tenant_id, account_id).more:
                return

    return handle


def schedule_due(engine: Engine) -> int:
    """Queue one check for every mailbox that is due. A check already waiting is not doubled."""
    with engine.connect() as connection:
        due = connection.execute(
            text("select id, tenant_id from sync_accounts_due('smtp_imap')")
        ).all()
    queued = 0
    for row in due:
        with tenant_session(engine, row.tenant_id) as session:
            if enqueue(
                session, "imap_sync", {"channel_account_id": str(row.id)}, dedupe_key=str(row.id)
            ):
                queued += 1
    return queued
