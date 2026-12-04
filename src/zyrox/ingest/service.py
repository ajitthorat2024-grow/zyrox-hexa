"""Ingestion (layer 2, guardrail G1): check, store the raw mail, record it, queue the next job.

"Save, then acknowledge" (Developer Guide 9.2): the raw file is written to S3 first, then the
message row and its `preprocess` job are written together in one short transaction, and only then
does the caller hear "accepted". A crash between the two steps leaves one stray file and no row; the
retry writes the same file again (its name comes from its content) and succeeds. S3 is never called
inside the database transaction.

Nothing here puts email text into Postgres, a log line or an audit row.
"""

import hashlib
import json
import logging
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.connectors.base import ChannelAccountRef, RawMessage
from zyrox.queue import enqueue

log = logging.getLogger("zyrox.ingest")

MAX_BYTES = 25 * 1024 * 1024  # Developer Guide 9.6
UNKNOWN_SENDER = "(unknown)"

Outcome = Literal["accepted", "duplicate", "quarantined"]


class TooLarge(Exception):
    """The message is over MAX_BYTES. It is not stored."""


@dataclass(frozen=True)
class IngestResult:
    message_id: UUID
    outcome: Outcome


@dataclass(frozen=True)
class Parsed:
    from_addr: str | None  # None means no usable sender: the message is quarantined
    from_name: str | None
    subject: str
    rfc822_message_id: str | None
    has_attachments: bool


def parse_headers(data: bytes) -> Parsed:
    """Read only what the message list needs. Never raises: unreadable mail has no sender."""
    try:
        message = BytesParser(policy=policy.default).parsebytes(data)
    except Exception:
        return Parsed(None, None, "", None, False)
    from_addr: str | None = None
    from_name: str | None = None
    try:
        header = message["From"]
        addresses = header.addresses if header is not None else ()
        if addresses:
            candidate = addresses[0].addr_spec
            if "@" in candidate and not any(c.isspace() for c in candidate):
                from_addr = candidate[:320]
                from_name = (addresses[0].display_name or None) and addresses[0].display_name[:200]
    except Exception:
        from_addr = None
    try:
        subject = str(message["Subject"] or "")[:998]
    except Exception:
        subject = ""
    try:
        message_id = str(message["Message-ID"] or "").strip()[:998] or None
    except Exception:
        message_id = None
    try:
        has_attachments = any(True for _ in message.iter_attachments())
    except Exception:
        has_attachments = False
    return Parsed(from_addr, from_name, subject, message_id, has_attachments)


def raw_key(tenant_id: UUID, received_at_year_month: str, sha256: str) -> str:
    return f"raw/{tenant_id}/{received_at_year_month}/{sha256}.eml"


def ingest(
    engine: Engine, store: ObjectStore, account: ChannelAccountRef, raw: RawMessage
) -> IngestResult:
    if len(raw.data) > MAX_BYTES:
        raise TooLarge
    sha256 = hashlib.sha256(raw.data).hexdigest()
    parsed = parse_headers(raw.data)
    key = raw_key(account.tenant_id, f"{raw.received_at:%Y/%m}", sha256)

    store.put(key, raw.data, "message/rfc822")  # 1. the raw file first, outside any transaction

    quarantined = parsed.from_addr is None
    with tenant_session(engine, account.tenant_id) as session:  # 2. message and job, or neither
        message_id = session.execute(
            text(
                "insert into inbound_messages (tenant_id, channel_account_id, external_id,"
                " rfc822_message_id, from_addr, from_name, subject, received_at, raw_ref, sha256,"
                " size_bytes, has_attachments, state, trace_id)"
                " values (:tenant, :account, :external, :rfc, :from_addr, :from_name, :subject,"
                " :received, :raw_ref, :sha, :size, :attach, :state, :trace)"
                " on conflict (channel_account_id, external_id) do nothing returning id"
            ),
            {
                "tenant": account.tenant_id,
                "account": account.id,
                "external": raw.external_id,
                "rfc": parsed.rfc822_message_id,
                "from_addr": parsed.from_addr or UNKNOWN_SENDER,
                "from_name": parsed.from_name,
                "subject": parsed.subject,
                "received": raw.received_at,
                "raw_ref": key,
                "sha": sha256,
                "size": len(raw.data),
                "attach": parsed.has_attachments,
                "state": "quarantined" if quarantined else "new",
                "trace": uuid4().hex,
            },
        ).scalar_one_or_none()
        if message_id is None:  # already ingested: the first copy wins and nothing changes
            existing = session.execute(
                text(
                    "select id from inbound_messages"
                    " where channel_account_id = :a and external_id = :e"
                ),
                {"a": account.id, "e": raw.external_id},
            ).scalar_one()
            return IngestResult(UUID(str(existing)), "duplicate")
        if quarantined:
            session.execute(
                text(
                    "insert into audit_events (tenant_id, actor_kind, action, gate, result,"
                    " subject_type, subject_id, detail)"
                    " values (:t, 'system', 'ingest.quarantined', 'G1', 'blocked', 'message',"
                    " :id, cast(:detail as jsonb))"
                ),
                {
                    "t": account.tenant_id,
                    "id": str(message_id),
                    "detail": json.dumps({"reason": "no_readable_sender"}),
                },
            )
        else:
            enqueue(
                session, "preprocess", {"message_id": str(message_id)}, dedupe_key=str(message_id)
            )
    outcome: Outcome = "quarantined" if quarantined else "accepted"
    log.info("message_ingested id=%s outcome=%s size=%s", message_id, outcome, len(raw.data))
    return IngestResult(UUID(str(message_id)), outcome)
