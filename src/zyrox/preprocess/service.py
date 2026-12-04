"""Preprocessing (layer 3): raw mail in, clean text and facts out (ADR-0006).

`preprocess` is pure: bytes in, a result out, no network. `make_handler` is the queue job around
it: read the raw file, write the clean-text document, then in one short step update the message and
queue the spam check. Running it twice is harmless.
"""

import json
import logging
from dataclasses import dataclass
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from zyrox.common.storage import ObjectStore
from zyrox.preprocess.headers import auth_results, signals
from zyrox.preprocess.htmltext import html_to_text
from zyrox.preprocess.language import detect_language
from zyrox.preprocess.quotes import strip_quoted
from zyrox.preprocess.threads import thread_key
from zyrox.queue import Handler, Job, PermanentError, enqueue

log = logging.getLogger("zyrox.preprocess")

MAX_TEXT_CHARS = 200_000
DOCUMENT_VERSION = 1

BodySource = Literal["plain", "html", "none"]


@dataclass(frozen=True)
class Preprocessed:
    document: dict[str, Any]  # stored in S3; holds the mail text
    language: str | None
    thread_key: str | None
    has_attachments: bool
    auth_results: dict[str, str]  # small fixed values only


def _content(part: EmailMessage) -> str:
    """A part's text. A wrong or unknown charset must not lose the mail: decode leniently."""
    try:
        return str(part.get_content())
    except Exception:
        payload = part.get_payload(decode=True)
        return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else ""


def extract_body(message: EmailMessage) -> tuple[str, BodySource]:
    try:
        plain = message.get_body(preferencelist=("plain",))
        if plain is not None:
            body = _content(cast(EmailMessage, plain))
            if body.strip():
                return body, "plain"
        html = message.get_body(preferencelist=("html",))
        if html is not None:
            body = html_to_text(_content(cast(EmailMessage, html)))
            if body.strip():
                return body, "html"
    except Exception:
        log.warning("body_unreadable")
    return "", "none"


def _normalise(body: str) -> tuple[str, bool]:
    body = body.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    if len(body) > MAX_TEXT_CHARS:
        return body[:MAX_TEXT_CHARS], True
    return body, False


def _has_attachments(message: EmailMessage) -> bool:
    try:
        return any(True for _ in message.iter_attachments())
    except Exception:
        return False


def preprocess(raw: bytes, subject: str | None = None) -> Preprocessed:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    if subject is None:
        try:
            subject = str(message["Subject"] or "")
        except Exception:
            subject = ""
    body, source = extract_body(message)
    body, truncated = _normalise(body)
    split = strip_quoted(body, subject)

    def header(name: str) -> str | None:
        try:
            value = message[name]
        except Exception:
            return None
        return None if value is None else str(value)

    document: dict[str, Any] = {
        "version": DOCUMENT_VERSION,
        "body_source": source,
        "reply": split.reply,
        "quoted": split.quoted,
        "signature": split.signature,
        "is_forward": split.is_forward,
        "truncated": truncated,
        "signals": signals(message),
    }
    return Preprocessed(
        document=document,
        language=detect_language(split.reply),
        thread_key=thread_key(header("References"), header("In-Reply-To"), header("Message-ID")),
        has_attachments=_has_attachments(message),
        auth_results=auth_results(message),
    )


def text_key(tenant_id: UUID, received_at: Any, message_id: UUID) -> str:
    return f"text/{tenant_id}/{received_at:%Y/%m}/{message_id}.json"


def make_handler(store: ObjectStore) -> Handler:
    def handle(session: Session, job: Job) -> None:
        message_id = UUID(str(job.payload["message_id"]))
        row = session.execute(
            text(
                "select raw_ref, state, subject, received_at from inbound_messages where id = :id"
            ),
            {"id": message_id},
        ).one_or_none()
        if row is None:
            raise PermanentError("the message no longer exists")
        if row.state != "new":
            return  # already preprocessed (or quarantined): running twice changes nothing
        result = preprocess(store.get(row.raw_ref), row.subject)
        key = text_key(job.tenant_id, row.received_at, message_id)
        store.put(key, json.dumps(result.document).encode(), "application/json")
        session.execute(
            text(
                "update inbound_messages set text_ref = :key, language = :lang,"
                " thread_key = :thread, has_attachments = :attach,"
                " auth_results = cast(:auth as jsonb), state = 'preprocessed', updated_at = now()"
                " where id = :id and state = 'new'"
            ),
            {
                "key": key,
                "lang": result.language,
                "thread": result.thread_key,
                "attach": result.has_attachments,
                "auth": json.dumps(result.auth_results),
                "id": message_id,
            },
        )
        enqueue(session, "spam_check", {"message_id": str(message_id)}, dedupe_key=str(message_id))
        log.info("message_preprocessed id=%s language=%s", message_id, result.language)

    return handle
