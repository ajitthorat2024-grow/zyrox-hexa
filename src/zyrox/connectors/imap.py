"""The IMAP connector: read new mail from a mailbox, without ever changing the mailbox (ADR-0008).

The bookmark is `UIDVALIDITY:NEXT_UID`. A UID is only meaningful together with the folder's
UIDVALIDITY, and the server changes that number when it renumbers the folder. If it differs from
the bookmark's, the bookmark is void and `fetch` starts again from a recent window (`reset`); the
caller then skips mail it already holds. The mailbox is opened read-only and bodies are fetched
with BODY.PEEK, so nothing is marked as read or moved.

This module only talks IMAP. Saving mail and moving the bookmark is `connectors/sync.py`.
"""

import imaplib
import json
import logging
import re
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Engine, text

from zyrox.common.config import get_settings
from zyrox.common.db import tenant_session
from zyrox.connectors.base import RawMessage

log = logging.getLogger("zyrox.imap")

MAX_BYTES = 25 * 1024 * 1024  # as ingestion (Developer Guide 9.6)
BATCH = 50  # messages per fetch, so a big mailbox is read in steps
TIMEOUT_SECONDS = 30.0

Tls = Literal["ssl", "starttls", "none"]
_SIZE = re.compile(rb"UID (\d+)")
_RFC822_SIZE = re.compile(rb"RFC822\.SIZE (\d+)")


class ImapAuthError(Exception):
    """The server refused the login. Retrying will not help until someone fixes the password."""


class ImapConfigError(Exception):
    """The mailbox settings are missing or not allowed. Retrying will not help."""


@dataclass(frozen=True)
class ImapConfig:
    host: str
    port: int
    username: str
    folder: str
    tls: Tls
    initial_days: int  # how far back the first check (or a check after a reset) looks

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "ImapConfig":
        try:
            host, username = str(data["host"]), str(data["username"])
            tls = str(data.get("tls", "ssl"))
            config = cls(
                host=host,
                port=int(data.get("port", 993)),
                username=username,
                folder=str(data.get("folder", "INBOX")),
                tls=tls,  # type: ignore[arg-type]
                initial_days=int(data.get("initial_days", 7)),
            )
        except (KeyError, TypeError, ValueError):
            raise ImapConfigError("incomplete mailbox settings") from None
        if config.tls not in ("ssl", "starttls", "none") or not (1 <= config.initial_days <= 90):
            raise ImapConfigError("invalid mailbox settings")
        if config.tls == "none" and get_settings().environment != "local":
            raise ImapConfigError("unencrypted IMAP is only allowed on a local machine")
        return config


@dataclass(frozen=True)
class Item:
    uid: int
    message: RawMessage | None  # None: over the size limit, not downloaded
    size: int | None = None  # the size the server reported, when known


@dataclass(frozen=True)
class Fetched:
    uidvalidity: int
    start_uid: int  # where this fetch began; the bookmark if nothing was found
    items: list[Item]  # ascending by uid
    reset: bool  # first check, or the server renumbered the folder
    more: bool  # the batch limit was reached; fetch again


def parse_cursor(cursor: str | None) -> tuple[int, int] | None:
    try:
        validity, _, next_uid = (cursor or "").partition(":")
        return int(validity), int(next_uid)
    except ValueError:
        return None


def make_cursor(uidvalidity: int, next_uid: int) -> str:
    return f"{uidvalidity}:{next_uid}"


def _open(config: ImapConfig) -> imaplib.IMAP4:
    context = ssl.create_default_context()
    if config.tls == "ssl":
        return imaplib.IMAP4_SSL(
            config.host, config.port, ssl_context=context, timeout=TIMEOUT_SECONDS
        )
    # nosemgrep: plain IMAP is refused by ImapConfig everywhere except a local machine (tests).
    client = imaplib.IMAP4(config.host, config.port, timeout=TIMEOUT_SECONDS)
    if config.tls == "starttls":
        client.starttls(context)
    return client


def _number(client: imaplib.IMAP4, name: str) -> int | None:
    values = client.response(name)[1]
    try:
        return int(values[-1]) if values and values[-1] is not None else None
    except (TypeError, ValueError):
        return None


def _uids(client: imaplib.IMAP4, *criteria: str) -> list[int]:
    status, data = client.uid("SEARCH", *criteria)
    if status != "OK" or not data or not data[0]:
        return []
    return sorted(int(u) for u in data[0].split())


def _sizes(client: imaplib.IMAP4, uids: list[int]) -> dict[int, int]:
    status, data = client.uid("FETCH", ",".join(map(str, uids)), "(RFC822.SIZE)")
    sizes: dict[int, int] = {}
    if status != "OK":
        return sizes
    for part in data:
        line = part if isinstance(part, bytes) else (part[0] if part else b"")
        uid, size = _SIZE.search(line), _RFC822_SIZE.search(line)
        if uid and size:
            sizes[int(uid.group(1))] = int(size.group(1))
    return sizes


def _download(client: imaplib.IMAP4, uid: int) -> RawMessage | None:
    status, data = client.uid("FETCH", str(uid), "(BODY.PEEK[] INTERNALDATE)")
    if status != "OK":
        return None
    body: bytes | None = None
    received = datetime.now(UTC)
    for part in data:
        if isinstance(part, tuple) and isinstance(part[1], bytes):
            body = part[1]
            stamp = imaplib.Internaldate2tuple(part[0])
            if stamp is not None:
                received = datetime(*stamp[:6], tzinfo=UTC)
    return None if body is None else RawMessage(str(uid), body, received)


def fetch(
    config: ImapConfig, password: str, cursor: str | None, now: datetime | None = None
) -> Fetched:
    """Read up to BATCH new messages after the bookmark. Never changes the mailbox."""
    client = _open(config)  # a connection problem raises, and the job retries later
    try:
        try:
            client.login(config.username, password)
        except imaplib.IMAP4.error:
            raise ImapAuthError("login refused") from None
        status, _ = client.select(f'"{config.folder}"', readonly=True)
        if status != "OK":
            raise ImapConfigError("folder not found")
        validity = _number(client, "UIDVALIDITY") or 0
        bookmark = parse_cursor(cursor)
        reset = bookmark is None or bookmark[0] != validity
        if bookmark is not None and not reset:
            start = bookmark[1]
        else:
            since = ((now or datetime.now(UTC)) - timedelta(days=config.initial_days)).strftime(
                "%d-%b-%Y"
            )
            recent = _uids(client, "SINCE", since)
            start = recent[0] if recent else (_number(client, "UIDNEXT") or 1)
        found = [u for u in _uids(client, "UID", f"{start}:*") if u >= start]  # `n:*` quirk
        batch = found[:BATCH]
        sizes = _sizes(client, batch) if batch else {}
        items = [
            Item(uid, None, sizes[uid])
            if sizes.get(uid, 0) > MAX_BYTES
            else Item(uid, _download(client, uid))
            for uid in batch
        ]
        return Fetched(validity, start, items, reset, len(found) > len(batch))
    finally:
        try:
            client.logout()
        except Exception:
            log.debug("imap_logout_failed")


def create_account(
    engine: Engine,
    tenant_id: UUID,
    address: str,
    *,
    host: str,
    username: str,
    secret_ref: str,
    port: int = 993,
    folder: str = "INBOX",
    tls: Tls = "ssl",
    initial_days: int = 7,
    display_name: str | None = None,
) -> UUID:
    """Register an IMAP mailbox. `secret_ref` is where the password lives, not the password."""
    config = {
        "host": host,
        "port": port,
        "username": username,
        "folder": folder,
        "tls": tls,
        "initial_days": initial_days,
    }
    ImapConfig.from_json(config)  # refuse settings that could never work
    with tenant_session(engine, tenant_id) as session:
        account_id = session.execute(
            text(
                "insert into channel_accounts"
                " (tenant_id, type, address, display_name, status, secret_ref, config)"
                " values (:t, 'smtp_imap', :address, :name, 'pending', :ref, cast(:cfg as jsonb))"
                " returning id"
            ),
            {
                "t": tenant_id,
                "address": address,
                "name": display_name,
                "ref": secret_ref,
                "cfg": json.dumps(config),
            },
        ).scalar_one()
    return UUID(str(account_id))
