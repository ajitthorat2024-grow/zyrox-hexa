"""The REST ingest connector: another system posts mail to us (ADR-0005).

It is push-only, so there is nothing to sync. This module holds what is specific to it: the API
key (shown once, stored as a hash) and turning a JSON message into a plain RFC 822 message, so
that everything after ingestion sees a single format.
"""

import hashlib
import hmac
import secrets
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import ClassVar
from uuid import UUID

from sqlalchemy import Engine, text

from zyrox.common.config import get_settings
from zyrox.common.db import tenant_session
from zyrox.connectors.base import REGISTRY, ChannelAccountRef, RawMessage

KEY_PREFIX = "zyx_"


def new_api_key() -> str:
    """256 bits of randomness. Show it to the person once; only its hash is kept."""
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    """Keyed hash (HMAC-SHA256 with APP_SECRET_KEY): a copy of the database alone cannot be used to
    check guesses. Keys are 256 random bits, so a slow password hash would only cost time per call.
    Changing APP_SECRET_KEY invalidates every key."""
    pepper = get_settings().app_secret_key.get_secret_value().encode()
    return hmac.new(pepper, key.encode(), hashlib.sha256).hexdigest()


def create_account(
    engine: Engine, tenant_id: UUID, address: str, display_name: str | None = None
) -> tuple[UUID, str]:
    """Make a REST mailbox and return (account id, API key). The key cannot be shown again."""
    key = new_api_key()
    with tenant_session(engine, tenant_id) as session:
        account_id = session.execute(
            text(
                "insert into channel_accounts"
                " (tenant_id, type, address, display_name, status, api_key_hash)"
                " values (:t, 'rest', :address, :name, 'connected', :hash) returning id"
            ),
            {"t": tenant_id, "address": address, "name": display_name, "hash": hash_key(key)},
        ).scalar_one()
    return UUID(str(account_id)), key


def authenticate(engine: Engine, key: str) -> ChannelAccountRef | None:
    """Find the mailbox a key belongs to, or None. Does not say why a key was refused."""
    if not key.startswith(KEY_PREFIX) or len(key) > 200:
        return None
    with engine.connect() as connection:
        found = connection.execute(
            text("select id, tenant_id, type, status from ingest_auth(:hash)"),
            {"hash": hash_key(key)},
        ).one_or_none()
    if found is None or found.type != "rest":
        return None
    return ChannelAccountRef(found.id, found.tenant_id, found.type, found.status)


def json_to_rfc822(
    sender: str, subject: str, body_text: str, to: str | None = None, external_id: str = ""
) -> bytes:
    """Build a plain message from JSON fields. Raises ValueError on a header with a line break."""
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to or "support@zyrox.invalid"
    message["Subject"] = subject
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(
        idstring=hashlib.sha256(external_id.encode()).hexdigest()[:12]
    )
    message.set_content(body_text)
    return message.as_bytes()


class RestConnector:
    type: ClassVar[str] = "rest"
    capabilities: ClassVar[frozenset[str]] = frozenset({"push"})

    def sync(self, account: ChannelAccountRef) -> list[RawMessage]:
        return []  # mail is pushed to /api/v1/messages; there is nothing to fetch

    def renew(self, account: ChannelAccountRef) -> None:
        return None


REGISTRY["rest"] = RestConnector
