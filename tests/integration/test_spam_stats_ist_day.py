"""PR-B: "Stopped today" counts the IST day, not the UTC day (spec: IST only on screen, rule 10).

Spec: .claude/reports/realmode-bugs-plan.md PR-B step 4 and acceptance test 4. Invented mail only.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.helpers import API, Person, sign_in_fully
from tests.integration.test_spam import (  # noqa: F401  (admin is a fixture)
    EMAILS,
    Admin,
    admin,
    process,
)
from zyrox.common.storage import ObjectStore
from zyrox.connectors.base import RawMessage
from zyrox.ingest import ingest
from zyrox.preprocess import make_handler as preprocess_handler
from zyrox.queue import run_once
from zyrox.spam import make_handler as spam_handler

IST = ZoneInfo("Asia/Kolkata")


def _ist_midnight() -> datetime:
    now = datetime.now(IST)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _two_spam_mails(app_engine: Engine, store: ObjectStore, account: object) -> list[str]:
    first = process(app_engine, store, account, "auto_reply")  # type: ignore[arg-type]
    data = (EMAILS / "auto_reply.eml").read_bytes().replace(b"auto1@", b"auto9@")
    result = ingest(
        app_engine,
        store,
        account,  # type: ignore[arg-type]
        RawMessage("second", data, datetime.now(UTC)),
    )
    handlers = {"preprocess": preprocess_handler(store), "spam_check": spam_handler(store)}
    while run_once(app_engine, handlers):
        pass
    assert result.message_id is not None
    return [str(first), str(result.message_id)]


def _stamp(
    owner_engine: Engine, message_id: str, when: datetime, reason: str = "auto_reply"
) -> None:
    with owner_engine.begin() as c:
        c.execute(
            text(
                "update spam_verdicts set created_at = :w, reason = :r"
                " where inbound_message_id = :m"
            ),
            {"w": when, "m": message_id, "r": reason},
        )


def test_a_verdict_at_2300_ist_yesterday_is_not_stopped_today(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    before, after = _two_spam_mails(app_engine, store, account)
    midnight = _ist_midnight()
    _stamp(owner_engine, before, midnight - timedelta(hours=1))  # 23:00 IST yesterday
    _stamp(owner_engine, after, midnight + timedelta(minutes=30))  # 00:30 IST today
    client = TestClient(app)
    sign_in_fully(client, person)
    assert client.get(f"{API}/spam/stats").json()["stopped_today"] == 1


def test_the_utc_date_does_not_decide_the_day(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    """00:30 IST is 19:00 UTC the day before; 23:00 IST is 17:30 UTC the day before today's IST
    midnight. Either way only the IST day counts."""
    person, account = admin
    late, early = _two_spam_mails(app_engine, store, account)
    midnight = _ist_midnight()
    just_before = midnight - timedelta(hours=1)
    just_after = midnight + timedelta(minutes=30)
    _stamp(owner_engine, late, just_before)
    _stamp(owner_engine, early, just_after)
    assert just_before.astimezone(UTC).date() == just_after.astimezone(UTC).date()
    client = TestClient(app)
    sign_in_fully(client, person)
    assert client.get(f"{API}/spam/stats").json()["stopped_today"] == 1


def test_virus_count_also_uses_the_ist_day(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    old, new = _two_spam_mails(app_engine, store, account)
    midnight = _ist_midnight()
    _stamp(owner_engine, old, midnight - timedelta(hours=1), "virus")
    _stamp(owner_engine, new, midnight + timedelta(minutes=30), "virus")
    client = TestClient(app)
    sign_in_fully(client, person)
    assert client.get(f"{API}/spam/stats").json()["viruses_today"] == 1


def test_another_tenants_spam_is_never_counted(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    make_person: Callable[..., Person],
) -> None:
    person, account = admin
    (mail, _) = _two_spam_mails(app_engine, store, account)
    _stamp(owner_engine, mail, _ist_midnight() + timedelta(minutes=30))
    other = make_person(role="admin")
    stranger = TestClient(app)
    sign_in_fully(stranger, other)
    assert stranger.get(f"{API}/spam/stats").json()["stopped_today"] == 0
    assert person.tenant_id != other.tenant_id
