"""Seeding helpers for the /stats tests (PR D2). Invented values only, reserved domains."""

from datetime import datetime, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, text

from tests.integration.fast_helpers import add_account

IST = ZoneInfo("Asia/Kolkata")
MARK_SUBJECT = "SUBJECT-ZQX-must-not-leak"
MARK_FROM = "zqx-sender@stats-leak.example"


def ist_midnight() -> datetime:
    return datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0)


def ist_at(day_offset: int, hour: int, minute: int = 0) -> datetime:
    """A moment on the IST day `day_offset` days from today (0 = today)."""
    return ist_midnight() + timedelta(days=day_offset, hours=hour, minutes=minute)


def add_mail(
    owner: Engine,
    tenant: UUID,
    when: datetime,
    *,
    account: UUID | None = None,
    subject: str = "Invented subject",
    from_addr: str = "sender@example.test",
) -> UUID:
    message = uuid4()
    acct = account or add_account(owner, tenant)
    with owner.begin() as c:
        c.execute(
            text(
                "insert into inbound_messages (id, tenant_id, channel_account_id, external_id,"
                " from_addr, subject, received_at, raw_ref, sha256, size_bytes, trace_id, state)"
                " values (:m, :t, :a, :x, :f, :s, :w, :r, :h, 1, 'tr', 'ready')"
            ),
            {
                "m": message,
                "t": tenant,
                "a": acct,
                "x": uuid4().hex,
                "f": from_addr,
                "s": subject,
                "w": when,
                "r": f"raw/{uuid4().hex}",
                "h": uuid4().hex,
            },
        )
    return message


def add_classification(
    owner: Engine,
    tenant: UUID,
    message: UUID,
    *,
    needs_person: bool,
    when: datetime | None = None,
) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                " confidence, method, needs_person, created_at)"
                " values (:t, :m, 'Billing', 'GENERAL', 0.9, 'rule', :n, coalesce(:w, now()))"
            ),
            {"t": tenant, "m": message, "n": needs_person, "w": when},
        )


def add_verdict(
    owner: Engine,
    tenant: UUID,
    message: UUID,
    *,
    reason: str = "spam",
    released: bool = False,
    when: datetime | None = None,
) -> None:
    verdict = "automated" if reason in ("auto_reply", "bounce", "newsletter") else "spam"
    with owner.begin() as c:
        c.execute(
            text(
                "insert into spam_verdicts (tenant_id, inbound_message_id, verdict, reason,"
                " released_at, created_at)"
                " values (:t, :m, :v, :r, case when :rel then now() end, coalesce(:w, now()))"
            ),
            {"t": tenant, "m": message, "v": verdict, "r": reason, "rel": released, "w": when},
        )
