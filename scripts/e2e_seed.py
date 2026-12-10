"""Create the fixed users the browser sign-in tests use. Local database only.

Secrets are derived from names, so the tests can compute the same codes without sharing a file.
"""

import base64
import hashlib
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine, create_engine, text

from zyrox.auth.seed import create_user
from zyrox.classify import make_handler as classify_handler
from zyrox.common.config import get_settings
from zyrox.common.db import make_engine
from zyrox.common.storage import ObjectStore
from zyrox.connectors import rest
from zyrox.connectors.base import ChannelAccountRef, RawMessage
from zyrox.ingest import ingest
from zyrox.llm import get_client
from zyrox.preprocess import make_handler as preprocess_handler
from zyrox.queue import run_once
from zyrox.spam import make_handler as spam_handler

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "emails"

TENANT = "E2E Co"
PASSWORD = "e2e-correct-horse-battery"  # noqa: S105  (a test-only value)
# name -> (role, has an authenticator already)
USERS = {
    "asha": ("admin", True),
    "new-admin": ("admin", False),
    "lockme": ("supervisor", True),
    "agent": ("agent", False),
    "again": ("admin", True),
    "inbox": ("admin", True),
}
MAILS = ("gmail_reply_plain", "auto_reply")  # one real customer mail, one automated mail


def email_for(name: str) -> str:
    return f"{name}@e2e.test"


def secret_for(name: str) -> str:
    digest = hashlib.sha256(f"zyrox-e2e:{name}".encode()).digest()[:20]
    return base64.b32encode(digest).decode().rstrip("=")


def feed_mail(owner: Engine) -> None:
    """Send the sample mails through the real ingest, preprocessing and spam check."""
    with owner.connect() as connection:
        tenant = connection.execute(
            text("select id from tenants where name = :n"), {"n": TENANT}
        ).scalar_one()
    engine = make_engine()
    store = ObjectStore.from_settings(get_settings())
    store.ensure_bucket()
    account_id, _key = rest.create_account(engine, tenant, "inbox@e2e.test")
    account = ChannelAccountRef(account_id, tenant, "rest", "connected")
    for name in MAILS:
        data = (FIXTURES / f"{name}.eml").read_bytes()
        ingest(engine, store, account, RawMessage(name, data, datetime.now(UTC)))
    handlers = {
        "preprocess": preprocess_handler(store),
        "spam_check": spam_handler(store),
        "classify": classify_handler(engine, store, get_client()),  # fake model: rules only
    }
    while run_once(engine, handlers):
        pass


def main() -> int:
    settings = get_settings()
    if settings.environment != "local":
        print("Refusing: the e2e users are for a local database only.", file=sys.stderr)
        return 1
    engine = create_engine(settings.migration_database_url.get_secret_value())
    with engine.begin() as connection:  # start from a clean slate every run
        tenant = connection.execute(
            text("select id from tenants where name = :n"), {"n": TENANT}
        ).scalar()
        if tenant is not None:
            for statement in (
                text("delete from jobs where tenant_id = :t"),
                text("delete from corrections where tenant_id = :t"),
                text("delete from llm_calls where tenant_id = :t"),
                text("delete from eval_runs where tenant_id = :t"),
                text("delete from classifications where tenant_id = :t"),
                text("delete from spam_verdicts where tenant_id = :t"),
                text("delete from sender_blocklist where tenant_id = :t"),
                text("delete from inbound_messages where tenant_id = :t"),
                text("delete from topics where tenant_id = :t"),
            ):
                connection.execute(statement, {"t": tenant})
            connection.execute(
                text("delete from channel_accounts where tenant_id = :t"), {"t": tenant}
            )
            connection.execute(text("delete from audit_events where tenant_id = :t"), {"t": tenant})
            connection.execute(
                text("delete from user_sessions where tenant_id = :t"), {"t": tenant}
            )
            connection.execute(
                text("delete from tenant_settings where tenant_id = :t"), {"t": tenant}
            )
            connection.execute(text("delete from users where tenant_id = :t"), {"t": tenant})
            connection.execute(text("delete from tenants where id = :t"), {"t": tenant})
    for name, (role, enrolled) in USERS.items():
        create_user(
            engine,
            email=email_for(name),
            tenant_name=TENANT,
            role=role,
            password=PASSWORD,
            name=f"{name.replace('-', ' ').title()} Tester",
            authenticator_secret=secret_for(name) if enrolled else None,
        )
    feed_mail(engine)
    print(f"Created {len(USERS)} e2e users and {len(MAILS)} mails in '{TENANT}'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
