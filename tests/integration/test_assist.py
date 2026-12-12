"""The personal assistant (ADR-0016): summary, why it matters, due date and a DRAFT reply."""

import json
import logging
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.helpers import API, Person, sign_in_fully
from tests.integration.test_classify import (
    BANK,
    PARCEL,
    Admin,
    admin,  # noqa: F401  (the fixture)
    api_uses_the_test_bucket,  # noqa: F401  (autouse fixture)
    feed_raw,
    make_personal,
    personal_answer,
)
from zyrox.classify import make_handler as classify_handler
from zyrox.classify.assist import make_handler as assist_handler
from zyrox.common.storage import ObjectStore
from zyrox.llm import FakeBackend, LlmClient, get_client
from zyrox.queue import run_once

SUMMARY = "SUMMARY-MARKER pay the electricity bill."
DRAFT = "DRAFT-MARKER I will pay it today. Regards"


def respond(level: str = "action_needed", *, due: str | None = "2026-12-20") -> LlmClient:
    def answer(_messages: Any, schema: dict[str, Any]) -> str:
        if "draft_reply" in schema.get("properties", {}):
            return json.dumps(
                {
                    "summary": SUMMARY,
                    "why_it_matters": "WHY-MARKER a late fee follows.",
                    "due_date": due,
                    "draft_reply": DRAFT,
                }
            )
        return personal_answer("Bank/transaction", "PAYMENT_DUE", level)

    return get_client(fake=FakeBackend(answer))


def run_all(app_engine: Engine, store: ObjectStore, client: LlmClient) -> None:
    handlers = {
        "classify": classify_handler(app_engine, store, client),
        "assist": assist_handler(app_engine, store, client),
    }
    while run_once(app_engine, handlers):
        pass


def notes(owner_engine: Engine, tenant_id: Any) -> list[Any]:
    with owner_engine.connect() as c:
        return list(
            c.execute(
                text("select * from assistant_notes where tenant_id = :t"), {"t": tenant_id}
            ).all()
        )


def test_action_needed_personal_mail_gets_notes_and_a_draft_that_is_never_sent(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    person, account = admin
    make_personal(owner_engine, account)
    message = feed_raw(app_engine, store, account, BANK % uuid4().hex.encode())
    with caplog.at_level(logging.DEBUG):
        run_all(app_engine, store, respond())
        run_all(app_engine, store, respond())  # running again changes nothing
    found = notes(owner_engine, person.tenant_id)
    assert len(found) == 1
    assert (found[0].summary, found[0].draft_reply) == (SUMMARY, DRAFT)
    assert str(found[0].due_date) == "2026-12-20"

    web = TestClient(app)
    sign_in_fully(web, person)
    detail = web.get(f"{API}/messages/{message}").json()
    assert detail["assist"]["draft_only"] is True
    assert detail["assist"]["draft_reply"] == DRAFT
    assert detail["assist"]["due_date"] == "2026-12-20"

    # Nothing is sent: the mailbox stays draft-only and no mail text reaches logs or audit.
    with owner_engine.connect() as c:
        mode = c.execute(
            text("select send_mode from channel_accounts where id = :a"), {"a": account.id}
        ).scalar_one()
        audit = str(
            c.execute(
                text("select detail from audit_events where action = 'message.assisted'"),
            )
            .scalars()
            .all()
        )
    assert mode == "draft_only"
    assert '"sent": false' in audit.lower() or "'sent': False" in audit
    for private in ("MARKER", "Payment received", "card payment"):
        assert private not in caplog.text and private not in audit


def test_only_personal_mail_that_needs_you_gets_notes(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())  # company mailbox
    run_all(app_engine, store, respond())
    assert notes(owner_engine, person.tenant_id) == []  # a company mailbox: no assistant

    make_personal(owner_engine, account)
    feed_raw(app_engine, store, account, BANK % uuid4().hex.encode())
    run_all(app_engine, store, respond("info_only"))
    assert notes(owner_engine, person.tenant_id) == []  # nothing is asked of the owner


def test_with_no_model_or_a_hostile_mail_there_are_no_notes_and_no_failure(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    make_personal(owner_engine, account)
    feed_raw(app_engine, store, account, BANK % uuid4().hex.encode())
    run_all(app_engine, store, get_client(fake=FakeBackend()))  # no model at all
    assert notes(owner_engine, person.tenant_id) == []
    with owner_engine.connect() as c:
        failed = c.execute(
            text("select count(*) from jobs where tenant_id = :t and status = 'failed'"),
            {"t": person.tenant_id},
        ).scalar_one()
    assert failed == 0


def test_notes_go_with_the_mail_when_it_is_purged(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    make_personal(owner_engine, account)
    message = feed_raw(app_engine, store, account, BANK % uuid4().hex.encode())
    run_all(app_engine, store, respond())
    assert len(notes(owner_engine, person.tenant_id)) == 1
    with owner_engine.begin() as c:  # what the retention purge does to the message row
        c.execute(text("delete from inbound_messages where id = :m"), {"m": message})
    assert notes(owner_engine, person.tenant_id) == []


def test_the_inbox_filters_needs_you_and_the_digest_counts_the_day(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    make_person: Callable[..., Person],
) -> None:
    person, account = admin
    make_personal(owner_engine, account)
    needs = feed_raw(app_engine, store, account, BANK % uuid4().hex.encode())
    run_all(app_engine, store, respond())
    feed_raw(app_engine, store, account, BANK % uuid4().hex.encode())
    run_all(app_engine, store, respond("promotional"))

    web = TestClient(app)
    sign_in_fully(web, person)
    everything = web.get(f"{API}/messages").json()["items"]
    only = web.get(f"{API}/messages", params={"needs_you": "true"}).json()["items"]
    assert len(everything) == 2
    assert [m["id"] for m in only] == [str(needs)]
    assert web.get(f"{API}/messages/digest").json() == {
        "needs_you": 1,
        "info_only": 0,
        "promotional": 1,
        "unsorted": 0,
    }

    other = make_person(role="agent")
    stranger = TestClient(app)
    sign_in_fully(stranger, other)
    assert stranger.get(f"{API}/messages/digest").json()["needs_you"] == 0
    assert stranger.get(f"{API}/messages", params={"needs_you": "true"}).json()["items"] == []


def test_an_unreachable_model_never_stores_a_fallback_note_on_any_attempt(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    """ADR-0020 point 4 leaves assist alone: no note at all is the only acceptable fallback."""
    from tests.integration.test_classify_defer import claim_mine
    from zyrox.queue import process

    class Real(FakeBackend):
        name = "ollama"

    from zyrox.llm import LlmUnavailable

    def unavailable(_m: Any, schema: dict[str, Any]) -> str:
        if "draft_reply" in schema.get("properties", {}):
            raise LlmUnavailable("down")
        return personal_answer("Bank/transaction", "PAYMENT_DUE", "action_needed")

    person, account = admin
    make_personal(owner_engine, account)
    feed_raw(app_engine, store, account, BANK % uuid4().hex.encode())
    client = get_client(fake=Real(unavailable))
    handlers = {
        "classify": classify_handler(app_engine, store, client),
        "assist": assist_handler(app_engine, store, client),
    }
    job = claim_mine(owner_engine, person.tenant_id, "classify")
    assert process(app_engine, job, handlers) == "done"
    for _ in range(5):
        job = claim_mine(owner_engine, person.tenant_id, "assist")
        process(app_engine, job, handlers)
        assert notes(owner_engine, person.tenant_id) == []
