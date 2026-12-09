"""The Gmail connector: connect a mailbox, sync it, keep its push watch alive (ADR-0009).

Push is only a hint. Every mailbox is also checked by polling, and `history.list` is the source of
truth, so a lost push costs latency and never mail. The bookmark is Gmail's `historyId`. It moves
only after the messages it covers are stored (one page of history at a time), and ingestion keys
messages by Gmail's message id, so reading a few twice cannot store a second copy.
"""

import base64
import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx
from sqlalchemy import Engine, text

from zyrox.auth import google as sign_in
from zyrox.common import secrets
from zyrox.common.config import Settings, get_settings
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.connectors import gmail_api as api
from zyrox.connectors.base import ChannelAccountRef, RawMessage
from zyrox.connectors.sync import SyncResult, skipped_too_large
from zyrox.ingest import MAX_BYTES, TooLarge, ingest
from zyrox.queue import Handler, Job, PermanentError, enqueue

log = logging.getLogger("zyrox.gmail")

INITIAL_DAYS = 2  # first check, or after the bookmark expired (Developer Guide 9.1)
MAX_MESSAGES_PER_RUN = 100
MAX_RUNS_PER_JOB = 10
RENEW_WITHIN = timedelta(hours=48)  # a watch lasts 7 days; renew when under 2 days are left


def redirect_uri(settings: Settings) -> str:
    return f"{settings.public_base_url.rstrip('/')}/api/v1/connectors/google/callback"


def authorization_url(settings: Settings, flow: sign_in.Flow) -> str:
    """Offline access and a fresh consent are both needed, or Google sends no refresh token."""
    query = {
        "client_id": settings.google_client_id,
        "redirect_uri": redirect_uri(settings),
        "response_type": "code",
        "scope": f"openid email {api.SCOPE}",
        "state": flow.state,
        "nonce": flow.nonce,
        "code_challenge": flow.challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
    }
    return f"{sign_in.AUTH_URL}?{urlencode(query)}"


def connect_account(engine: Engine, tenant_id: UUID, address: str, refresh_token: str) -> UUID:
    """Create the mailbox (or refresh a reconnected one) and keep its refresh token by reference."""
    address = address.strip().lower()
    digest = hashlib.sha256(address.encode()).hexdigest()[:16]
    ref = secrets.store_secret(f"gmail-{tenant_id}-{digest}", refresh_token)
    with tenant_session(engine, tenant_id) as session:
        account_id = session.execute(
            text(
                "insert into channel_accounts (tenant_id, type, address, status, secret_ref)"
                " values (:t, 'gmail', :a, 'pending', :ref)"
                " on conflict (tenant_id, type, (lower(address))) do update"
                " set secret_ref = :ref, status = 'pending', last_error = null, updated_at = now()"
                " returning id"
            ),
            {"t": tenant_id, "a": address, "ref": ref},
        ).scalar_one()
        enqueue(session, "gmail_sync", {"channel_account_id": str(account_id)},
                dedupe_key=str(account_id))  # fmt: skip
        enqueue(session, "gmail_watch", {"channel_account_id": str(account_id)},
                dedupe_key=str(account_id))  # fmt: skip
    return UUID(str(account_id))


# --- reading an account ---------------------------------------------------------------------


def _load(
    engine: Engine, tenant_id: UUID, account_id: UUID
) -> tuple[ChannelAccountRef, str | None, str | None]:
    """(the mailbox, where its refresh token is kept, its bookmark)."""
    with tenant_session(engine, tenant_id) as session:
        row = session.execute(
            text(
                "select a.id, a.tenant_id, a.type, a.status, a.secret_ref, c.cursor_value"
                " from channel_accounts a left join sync_cursors c on c.channel_account_id = a.id"
                " where a.id = :id"
            ),
            {"id": account_id},
        ).one_or_none()
    if row is None or row.type != "gmail":
        raise PermanentError("the mailbox no longer exists")
    account = ChannelAccountRef(row.id, row.tenant_id, row.type, row.status)
    return account, row.secret_ref, row.cursor_value


def _set_status(
    engine: Engine, account: ChannelAccountRef, status: str | None, error: str | None
) -> None:
    with tenant_session(engine, account.tenant_id) as session:
        session.execute(
            text(
                "update channel_accounts set status = coalesce(:s, status), last_error = :e,"
                " updated_at = now() where id = :id"
            ),
            {"s": status, "e": error, "id": account.id},
        )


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


def _known(engine: Engine, account: ChannelAccountRef, external_id: str) -> bool:
    with tenant_session(engine, account.tenant_id) as session:
        return (
            session.execute(
                text(
                    "select 1 from inbound_messages"
                    " where channel_account_id = :a and external_id = :e"
                ),
                {"a": account.id, "e": external_id},
            ).first()
            is not None
        )


def _access(
    engine: Engine, account: ChannelAccountRef, secret_ref: str | None, http: httpx.Client
) -> str:
    """A fresh access token. A refused or missing refresh token means a person must reconnect."""
    try:
        return api.refresh_access_token(get_settings(), http, secrets.resolve(secret_ref))
    except (api.ReauthNeeded, secrets.SecretUnavailable) as error:
        _set_status(engine, account, "error", "ReauthNeeded")
        raise PermanentError("ReauthNeeded") from error
    except Exception as error:
        _set_status(engine, account, None, type(error).__name__)
        raise


# --- syncing --------------------------------------------------------------------------------


class _Run:
    """One bounded pass over a mailbox."""

    def __init__(self, engine: Engine, store: ObjectStore, account: ChannelAccountRef,
                 gmail: api.GmailApi) -> None:  # fmt: skip
        self.engine, self.store, self.account, self.gmail = engine, store, account, gmail
        self.stored = self.skipped = self.large = 0
        self.budget = MAX_MESSAGES_PER_RUN
        self.more = False

    def take(self, message_id: str) -> bool:
        """Store one message. False means stop here (run limit reached)."""
        if _known(self.engine, self.account, message_id):
            return True
        if self.budget <= 0:
            self.more = True
            return False
        try:
            data, internal_ms = self.gmail.raw_message(message_id)
        except api.MessageGone:
            return True  # deleted before we got to it
        self.budget -= 1
        received = (
            datetime.fromtimestamp(internal_ms / 1000, UTC) if internal_ms else datetime.now(UTC)
        )
        try:
            ingest(self.engine, self.store, self.account, RawMessage(message_id, data, received))
            self.stored += 1
        except TooLarge:
            self.large += 1
            skipped_too_large(
                self.engine, self.account, "gmail", len(data), MAX_BYTES, message_id=message_id
            )
        return True

    def resync(self) -> None:
        """Read recent inbox mail, then set the bookmark to where the mailbox was *before* the
        listing, so anything that arrives meanwhile is read next time rather than missed."""
        _, history_id = self.gmail.profile()
        token: str | None = None
        while True:
            page = self.gmail.list_messages(f"newer_than:{INITIAL_DAYS}d in:inbox", token)
            for item in page.get("messages", []):
                if not self.take(str(item["id"])):
                    return  # run limit: no bookmark yet, the next run lists again (and skips known)
            token = page.get("nextPageToken")
            if not token:
                break
        _save_cursor(self.engine, self.account, history_id)

    def incremental(self, start: str) -> bool:
        """Follow history from the bookmark. False if the bookmark has expired.

        A page token only works with the same start id, so paging keeps `start` fixed while the
        saved bookmark advances page by page (a crash resumes from the last page stored).
        """
        token: str | None = None
        newest = start
        while True:
            try:
                page = self.gmail.history(start, token)
            except api.HistoryExpired:
                return False
            for record in page.get("history", []):
                for added in record.get("messagesAdded", []):
                    if not self.take(str(added["message"]["id"])):
                        self._advance(start, newest)
                        return True
                newest = str(max(int(newest), int(record["id"])))
            token = page.get("nextPageToken")
            if not token:
                newest = str(max(int(newest), int(page.get("historyId") or newest)))
                self._advance(start, newest)
                return True
            self._advance(start, newest)

    def _advance(self, start: str, newest: str) -> None:
        if int(newest) > int(start):
            _save_cursor(self.engine, self.account, newest)


def sync_once(
    engine: Engine,
    store: ObjectStore,
    tenant_id: UUID,
    account_id: UUID,
    http: httpx.Client | None = None,
) -> SyncResult:
    account, secret_ref, cursor = _load(engine, tenant_id, account_id)
    if account.status == "paused":
        return SyncResult()
    client = http or httpx.Client()
    gmail = api.GmailApi(
        _access(engine, account, secret_ref, client), client, api.limiter_for(str(account.id))
    )
    run = _Run(engine, store, account, gmail)
    try:
        if cursor is None:
            run.resync()
        elif not run.incremental(cursor):
            log.warning("gmail_history_expired account=%s", account.id)
            run.resync()
    except api.OutOfBudget:
        run.more = True  # quota used up for now: the next check carries on
    except Exception as error:
        _set_status(engine, account, None, type(error).__name__)
        raise
    _set_status(engine, account, "connected", None)
    log.info("gmail_synced account=%s stored=%s too_large=%s more=%s",
             account.id, run.stored, run.large, run.more)  # fmt: skip
    return SyncResult(run.stored, 0, run.large, run.more)


def renew_watch(
    engine: Engine, tenant_id: UUID, account_id: UUID, http: httpx.Client | None = None
) -> datetime | None:
    """Ask Gmail to push INBOX changes to our topic, and remember when that lapses."""
    topic = get_settings().gmail_pubsub_topic
    if not topic:
        return None  # polling only
    account, secret_ref, _ = _load(engine, tenant_id, account_id)
    client = http or httpx.Client()
    gmail = api.GmailApi(
        _access(engine, account, secret_ref, client), client, api.limiter_for(str(account.id))
    )
    try:
        _, expiration_ms = gmail.watch(topic)
    except api.OutOfBudget:
        return None
    except Exception as error:
        _set_status(engine, account, None, type(error).__name__)
        raise
    expires = datetime.fromtimestamp(expiration_ms / 1000, UTC)
    with tenant_session(engine, tenant_id) as session:
        session.execute(
            text(
                "insert into sync_cursors (channel_account_id, tenant_id, watch_expires_at)"
                " values (:a, :t, :w) on conflict (channel_account_id)"
                " do update set watch_expires_at = :w, updated_at = now()"
            ),
            {"a": account.id, "t": tenant_id, "w": expires},
        )
    return expires


# --- jobs and scheduling --------------------------------------------------------------------


def make_sync_handler(engine: Engine, store: ObjectStore) -> Handler:
    def handle(_session: object, job: Job) -> None:
        account_id = UUID(str(job.payload["channel_account_id"]))
        for _ in range(MAX_RUNS_PER_JOB):
            if not sync_once(engine, store, job.tenant_id, account_id).more:
                return

    return handle


def make_watch_handler(engine: Engine) -> Handler:
    def handle(_session: object, job: Job) -> None:
        renew_watch(engine, job.tenant_id, UUID(str(job.payload["channel_account_id"])))

    return handle


def _queue(engine: Engine, rows: Any, kind: str) -> int:
    queued = 0
    for row in rows:
        with tenant_session(engine, row.tenant_id) as session:
            if enqueue(session, kind, {"channel_account_id": str(row.id)}, dedupe_key=str(row.id)):
                queued += 1
    return queued


def schedule_sync(engine: Engine) -> int:
    """Poll every mailbox once a minute: the safety net under push."""
    with engine.connect() as connection:
        due = connection.execute(text("select id, tenant_id from sync_accounts_due('gmail')")).all()
    return _queue(engine, due, "gmail_sync")


def schedule_watch(engine: Engine) -> int:
    """Queue a watch renewal for mailboxes with no watch or less than 48 hours left."""
    if not get_settings().gmail_pubsub_topic:
        return 0
    with engine.connect() as connection:
        due = connection.execute(
            text("select id, tenant_id from watch_accounts_due('gmail', :within)"),
            {"within": RENEW_WITHIN},
        ).all()
    return _queue(engine, due, "gmail_watch")


# --- the push webhook -----------------------------------------------------------------------


def push_target(engine: Engine, body: dict[str, Any]) -> tuple[UUID, UUID] | None:
    """Which mailbox a Pub/Sub push is about: (tenant id, account id), or None if unknown."""
    try:
        payload = json.loads(base64.b64decode(body["message"]["data"]))
        address = str(payload["emailAddress"])
    except (KeyError, TypeError, ValueError):
        return None
    with engine.connect() as connection:
        row = connection.execute(
            text("select id, tenant_id from account_for_address('gmail', :a)"), {"a": address}
        ).first()
    return None if row is None else (UUID(str(row.tenant_id)), UUID(str(row.id)))


def queue_sync_for_push(engine: Engine, tenant_id: UUID, account_id: UUID) -> None:
    """Record the push as a sync job. A job already waiting absorbs it (debounce)."""
    with tenant_session(engine, tenant_id) as session:
        enqueue(session, "gmail_sync", {"channel_account_id": str(account_id)},
                dedupe_key=str(account_id))  # fmt: skip
