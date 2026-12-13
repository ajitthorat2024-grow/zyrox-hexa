"""Seeding helpers for the spam content-rule tests (SYN-FIX-c). Generator data only."""

from datetime import UTC, datetime
from email.message import EmailMessage
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from tests.integration.fast_helpers import add_account
from zyrox.common.storage import ObjectStore
from zyrox.connectors.base import ChannelAccountRef, RawMessage
from zyrox.ingest import ingest
from zyrox.preprocess import make_handler as preprocess_handler
from zyrox.queue import run_once
from zyrox.synthetic.emails import SyntheticEmail, generate
from zyrox.synthetic.rng import SEED
from zyrox.synthetic.world import build_world

_MAILS: list[SyntheticEmail] = []


def mails() -> list[SyntheticEmail]:
    if not _MAILS:
        _MAILS.extend(generate(build_world(), count=800, seed=SEED))
    return _MAILS


def spam_mail(index: int = 0) -> SyntheticEmail:
    return [m for m in mails() if m.is_spam][index]


def normal_mail(index: int = 0) -> SyntheticEmail:
    return [m for m in mails() if not m.is_spam][index]


def to_eml(mail: SyntheticEmail, *, unique: str | None = None) -> bytes:
    """A plain RFC 822 message with clean headers (no bulk or auto-reply signals)."""
    msg = EmailMessage()
    msg["From"] = f"{mail.from_name} <{mail.from_addr}>"
    msg["To"] = mail.to_addr
    msg["Subject"] = mail.subject
    msg["Date"] = mail.date.strftime("%a, %d %b %Y %H:%M:%S +0000")
    msg["Message-ID"] = f"<{unique or uuid4().hex}@synthetic.example>"
    msg.set_content(mail.body)
    return msg.as_bytes()


def account_ref(owner: Engine, tenant: UUID) -> ChannelAccountRef:
    return ChannelAccountRef(add_account(owner, tenant), tenant, "rest", "connected")


def ingest_preprocessed(
    app_engine: Engine, store: ObjectStore, account: ChannelAccountRef, mail: SyntheticEmail
) -> UUID:
    """Ingest and preprocess only (state `preprocessed`, text stored, spam_check job pending)."""
    result = ingest(
        app_engine, store, account, RawMessage(uuid4().hex, to_eml(mail), datetime.now(UTC))
    )
    assert result.message_id is not None
    run_once(app_engine, {"preprocess": preprocess_handler(store)})
    return result.message_id


def make_ready_without_a_check(owner: Engine, tenant: UUID, message: UUID) -> None:
    """What mail looked like before the content rules: ready, a classify job, no spam verdict."""
    with owner.begin() as c:
        c.execute(
            text("delete from jobs where kind = 'spam_check' and tenant_id = :t"), {"t": tenant}
        )
        c.execute(text("update inbound_messages set state = 'ready' where id = :m"), {"m": message})
        c.execute(
            text(
                "insert into jobs (tenant_id, kind, payload, dedupe_key) values (:t, 'classify',"
                " jsonb_build_object('message_id', cast(:m as text)), :m) on conflict do nothing"
            ),
            {"t": tenant, "m": str(message)},
        )


def seed_ready(
    app_engine: Engine,
    owner: Engine,
    store: ObjectStore,
    account: ChannelAccountRef,
    mail: SyntheticEmail,
) -> UUID:
    message = ingest_preprocessed(app_engine, store, account, mail)
    make_ready_without_a_check(owner, account.tenant_id, message)
    return message


def state_of(owner: Engine, message: UUID) -> str:
    with owner.connect() as c:
        return str(
            c.execute(
                text("select state from inbound_messages where id = :m"), {"m": message}
            ).scalar_one()
        )


def verdicts_of(owner: Engine, message: UUID) -> list[tuple[str, str | None, list[str]]]:
    with owner.connect() as c:
        rows = c.execute(
            text(
                "select verdict, reason, filters from spam_verdicts"
                " where inbound_message_id = :m order by id"
            ),
            {"m": message},
        ).all()
    return [(r.verdict, r.reason, list(r.filters)) for r in rows]


def clean_up(owner: Engine, tenants: list[UUID]) -> None:
    with owner.begin() as c:
        for tenant in tenants:
            for table in (
                "jobs",
                "corrections",
                "classifications",
                "spam_verdicts",
                "sender_blocklist",
                "inbound_messages",
                "channel_accounts",
            ):
                c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": tenant})  # noqa: S608
