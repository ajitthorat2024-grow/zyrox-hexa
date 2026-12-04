"""POST /api/v1/messages: another system sends us mail (ADR-0005).

Authenticated by an API key, not a session. The body is JSON (we build the email from its fields)
or the raw message as `message/rfc822`. The answer is 202 with the message id; sending the same
message again returns the same id and changes nothing.
"""

import hashlib
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from apps.api.deps import EngineDep, StoreDep
from zyrox.auth.errors import AuthError
from zyrox.connectors import rest
from zyrox.connectors.base import ChannelAccountRef, RawMessage
from zyrox.ingest import MAX_BYTES, TooLarge, ingest

router = APIRouter(prefix="/api/v1", tags=["ingest"])


class JsonMessage(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    external_id: str = Field(min_length=1, max_length=255)
    sender: str = Field(alias="from", min_length=3, max_length=320)
    subject: str = Field(default="", max_length=998)
    body_text: str = Field(default="", max_length=MAX_BYTES // 2)
    to: str | None = Field(default=None, max_length=320)


class MessageAccepted(BaseModel):
    message_id: UUID
    status: Literal["accepted", "duplicate", "quarantined"]


_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {"schema": JsonMessage.model_json_schema(by_alias=True)},
            "message/rfc822": {"schema": {"type": "string", "format": "binary"}},
        },
    }
}


def _unauthorized() -> AuthError:
    return AuthError(401, "invalid_key", "A valid API key is required.")


def _account(engine: EngineDep, authorization: str | None) -> ChannelAccountRef:
    scheme, _, key = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not key:
        raise _unauthorized()
    account = rest.authenticate(engine, key.strip())
    if account is None:
        raise _unauthorized()
    if account.status not in ("connected", "pending"):
        raise AuthError(403, "mailbox_paused", "This mailbox is not accepting mail.")
    return account


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BYTES:
        raise AuthError(413, "too_large", "The message is larger than 25 MB.")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BYTES:  # also covers a body with no or a wrong Content-Length
            raise AuthError(413, "too_large", "The message is larger than 25 MB.")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/messages", status_code=202, openapi_extra=_BODY)
async def post_message(
    request: Request,
    engine: EngineDep,
    store: StoreDep,
    authorization: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(max_length=255)] = None,
) -> MessageAccepted:
    account = await run_in_threadpool(_account, engine, authorization)  # before reading the body
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    body = await _read_body(request)
    if content_type == "application/json":
        try:
            fields = JsonMessage.model_validate_json(body)
            data = rest.json_to_rfc822(
                fields.sender, fields.subject, fields.body_text, fields.to, fields.external_id
            )
        except (ValidationError, ValueError) as error:
            raise AuthError(422, "invalid_message", "The message fields are not valid.") from error
        external_id = fields.external_id
    elif content_type == "message/rfc822":
        data = body
        external_id = idempotency_key or ""  # empty: ingestion derives it from the content below
    else:
        raise AuthError(415, "unsupported_type", "Send application/json or message/rfc822.")
    raw = RawMessage(external_id or _content_id(data), data, datetime.now(UTC))
    try:
        result = await run_in_threadpool(ingest, engine, store, account, raw)
    except TooLarge as error:
        raise AuthError(413, "too_large", "The message is larger than 25 MB.") from error
    return MessageAccepted(message_id=result.message_id, status=result.outcome)


def _content_id(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()
