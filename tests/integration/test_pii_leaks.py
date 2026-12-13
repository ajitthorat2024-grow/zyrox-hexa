# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""RED-AUDIT PR c (ADR-0024): a tainted mail goes through the whole pipeline and no raw personal
data reaches the model, the logs, or any stored row. Invented data only (ADR-0012).

Interface assumed (the coder must match, or tell QA):
- The classify job handler reads `inbound_messages.from_name` and passes it as `known_names` to
  `decide`; `decide` hides those names anywhere in the text (the matched customer name is passed
  the same way when a caller has one).
- `classifications.reason` is masked with `redact()` before the insert (the model's text, which can
  echo a phone number or a name after a cue word).
- `corrections.reason` is masked with `redact()` on write, in `zyrox.classify.corrections.correct`.
  Clean reasons ("Angry about a parcel", "Confirmed") are stored as typed.
- The embedder input is `redact(subject + " " + body, known_names=...)`.
- `assistant_notes` (summary, draft) is stored exactly as the model wrote it: by design, not masked.
"""

import json
import logging
from collections.abc import Callable
from datetime import UTC, date
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.fakes.customer import a_small_world
from tests.integration.customer_helpers import add_source  # noqa: F401
from tests.integration.customer_job_helpers import (
    KIND,
    active_admin,  # noqa: F401  (fixture)
    handler_for,
    links,
)
from tests.integration.fast_route_helpers import CountingEmbedder
from tests.integration.helpers import sign_in_fully
from tests.integration.test_classify import (
    PARCEL,
    PARCEL_ANSWER,
    Admin,
    admin,  # noqa: F401  (fixture)
    api_uses_the_test_bucket,  # noqa: F401  (autouse fixture)
    classified_parcel,
    feed_raw,
    fix,
    make_personal,
)
from tests.integration.test_classify_defer import claim_mine
from tests.pii_helpers import CROSS_SECTION, all_values, leaks, text_of
from zyrox.classify import make_handler as classify_handler
from zyrox.classify.assist import make_handler as assist_handler
from zyrox.common.storage import ObjectStore
from zyrox.llm import FakeBackend, LlmClient, get_client
from zyrox.queue import process, run_once

SENDER_NAME = "Leela Menon"  # the display name in From: a known name, no cue word near it
REASON_PHONE = "98000 00077"
REASON_EMAIL = "reason.echo@mail.example.test"
REASON_NAME = "Kabir Sethi"  # after "Mr": a cue the engine knows
MODEL_REASON = f"Mr {REASON_NAME} asked for help, phone {REASON_PHONE}, mail {REASON_EMAIL}"
REASON_VALUES = [REASON_NAME, REASON_PHONE, REASON_EMAIL]
KNOWN_VALUES = [SENDER_NAME, SENDER_NAME.lower()]
DRAFT = "Dear [NAME], I will pay it today. Regards"
SWEEP_TABLES = (
    "audit_events",
    "jobs",
    "llm_calls",
    "eval_runs",
    "classifications",
    "customer_links",
    "corrections",
)
# name-myname-01 asks to cancel an order, which a company-mailbox rule settles without the model.
COMPANY_IDS = [i for i in CROSS_SECTION if i != "name-myname-01"]


def tainted_mail(sender: str, ids: list[str]) -> bytes:
    body = "\n".join([*(text_of(i) for i in ids), text_of("name-known-sender-01")])
    return (
        f"From: {SENDER_NAME} <{sender}>\r\nTo: support@acme.example\r\n"
        f"Subject: Mail asha.demo@mail.example.test about my purchase\r\n"
        f"Message-ID: <pii-{uuid4().hex}@example.test>\r\n"
        "MIME-Version: 1.0\r\nContent-Type: text/plain; charset=utf-8\r\n"
        "Content-Transfer-Encoding: 8bit\r\n\r\n"
        f"{body}\r\n"
    ).encode()


class Spy:
    """A fake model that records every message it receives and answers by the schema."""

    def __init__(
        self, *, reason: str = MODEL_REASON, invalid: bool = False, fixed: str | None = None
    ) -> None:
        self.seen: list[list[dict[str, str]]] = []
        self.reason, self.invalid, self.fixed = reason, invalid, fixed

    def respond(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        self.seen.append(messages)
        if self.fixed is not None:
            return self.fixed
        if self.invalid:
            return "not json " + " ".join(all_values())  # tries to echo the private values
        if "draft_reply" in schema.get("properties", {}):
            return json.dumps(
                {"summary": "a\nb", "why_it_matters": "w", "due_date": None, "draft_reply": DRAFT}
            )
        return json.dumps(
            {
                "action_level": "action_needed",
                "topic": "Other",
                "intent": "OTHER",
                "order_id": None,
                "reason": self.reason,
            }
        )

    def client(self) -> LlmClient:
        return get_client(fake=FakeBackend(self.respond))

    @property
    def sent(self) -> str:
        return "\n".join(m["content"] for call in self.seen for m in call)


def run_personal(
    app_engine: Engine, store: ObjectStore, spy: Spy, embedder: CountingEmbedder | None = None
) -> None:
    client = spy.client()
    handlers = {
        "classify": classify_handler(app_engine, store, client, embedder=embedder),
        "assist": assist_handler(app_engine, store, client),
    }
    while run_once(app_engine, handlers):
        pass


def sweep(owner: Engine, tenant: UUID) -> dict[str, str]:
    """Every row of the tenant in the audited tables, as JSON text, per table."""
    out: dict[str, str] = {}
    with owner.connect() as c:
        for table in SWEEP_TABLES:
            rows = c.execute(
                text(f"select row_to_json(t)::text from {table} t where tenant_id = :t"),  # noqa: S608
                {"t": tenant},
            ).scalars()
            out[table] = "\n".join(rows)
    return out


def personal_mail(app_engine: Engine, owner: Engine, store: ObjectStore, account: Any) -> UUID:
    make_personal(owner, account)
    return feed_raw(
        app_engine, store, account, tainted_mail("leela.menon@mail.example.test", CROSS_SECTION)
    )


# ---- classify and assist, personal mailbox -------------------------------------------------


def test_the_model_never_receives_a_raw_value_in_classify_or_assist(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    _, account = admin
    personal_mail(app_engine, owner_engine, store, account)
    spy = Spy()
    run_personal(app_engine, store, spy)
    kinds = {m["content"][:12] for call in spy.seen for m in call if m["role"] == "system"}
    assert len(spy.seen) >= 2 and len(kinds) >= 2, "both classify and assist must have run"
    assert leaks(spy.sent, [*all_values(), *KNOWN_VALUES]) == []
    assert "[NAME]" in spy.sent


def test_the_sender_display_name_is_hidden_wherever_it_appears_in_the_prompts(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    _, account = admin
    personal_mail(app_engine, owner_engine, store, account)
    spy = Spy()
    run_personal(app_engine, store, spy)
    assert SENDER_NAME not in spy.sent and SENDER_NAME.lower() not in spy.sent


def test_a_model_reason_that_echoes_a_phone_email_or_name_is_stored_masked(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    _, account = admin
    message = personal_mail(app_engine, owner_engine, store, account)
    run_personal(app_engine, store, Spy())
    with owner_engine.connect() as c:
        reason = c.execute(
            text("select reason from classifications where inbound_message_id = :m"),
            {"m": message},
        ).scalar_one()
    assert leaks(reason, REASON_VALUES) == []
    assert "asked for help" in reason  # masked, not erased


def test_the_embedder_input_holds_no_raw_value(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    _, account = admin
    personal_mail(app_engine, owner_engine, store, account)
    embedder = CountingEmbedder()
    run_personal(app_engine, store, Spy(), embedder)
    sent = "\n".join(t for call in embedder.calls for t in call)
    assert embedder.calls, "the embedder must have been called"
    assert leaks(sent) == []


def test_assistant_notes_are_stored_as_the_model_wrote_them_by_design(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    """Design (ADR-0024 lists classify reason and corrections only): notes are not re-masked.

    The prompt was masked, so the draft can only echo masked text such as `[NAME]`; the owner
    sees it as written. If this decision changes, this test must change with it.
    """
    _, account = admin
    message = personal_mail(app_engine, owner_engine, store, account)
    run_personal(app_engine, store, Spy())
    with owner_engine.connect() as c:
        draft = c.execute(
            text("select draft_reply from assistant_notes where inbound_message_id = :m"),
            {"m": message},
        ).scalar_one()
    assert draft == DRAFT


def test_logs_and_every_stored_row_hold_no_raw_value_after_a_tainted_personal_mail(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    caplog: pytest.LogCaptureFixture,
) -> None:
    person, account = admin
    personal_mail(app_engine, owner_engine, store, account)
    with caplog.at_level(logging.DEBUG):
        run_personal(app_engine, store, Spy(), CountingEmbedder())
    everything = [*all_values(), *KNOWN_VALUES, *REASON_VALUES]
    assert leaks(caplog.text, everything) == []
    rows = sweep(owner_engine, person.tenant_id)
    assert rows["classifications"] and rows["audit_events"], "not vacuous"
    for table, dump in rows.items():
        assert leaks(dump, everything) == [], f"raw value stored in {table}"


def test_a_model_that_echoes_the_mail_in_invalid_output_leaves_it_nowhere(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    caplog: pytest.LogCaptureFixture,
) -> None:
    person, account = admin
    personal_mail(app_engine, owner_engine, store, account)
    with caplog.at_level(logging.DEBUG):
        run_personal(app_engine, store, Spy(invalid=True))
    everything = [*all_values(), *KNOWN_VALUES]
    assert leaks(caplog.text, everything) == []
    for table, dump in sweep(owner_engine, person.tenant_id).items():
        assert leaks(dump, everything) == [], f"raw value stored in {table}"


def test_an_embedder_failure_that_quotes_the_text_is_logged_without_it(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, account = admin
    personal_mail(app_engine, owner_engine, store, account)

    class Quoting(CountingEmbedder):
        def embed(self, texts: list[str]) -> list[list[float]]:
            raise RuntimeError("failed on " + " | ".join(texts))

    with caplog.at_level(logging.DEBUG):
        run_personal(app_engine, store, Spy(), Quoting())
    assert leaks(caplog.text) == []


# ---- classify, company mailbox, and the customer link ----------------------------------------


def test_logs_and_rows_hold_no_raw_value_for_a_company_mail_through_classify_and_customer_link(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    active_admin: tuple[Admin, UUID],
    caplog: pytest.LogCaptureFixture,
) -> None:
    (person, account), _source = active_admin
    message = feed_raw(
        app_engine, store, account, tainted_mail("asha.rao@mail-1.example", COMPANY_IDS)
    )
    spy = Spy()
    with caplog.at_level(logging.DEBUG):
        while run_once(app_engine, {"classify": classify_handler(app_engine, store, spy.client())}):
            pass
        job = claim_mine(owner_engine, person.tenant_id, KIND)
        assert process(app_engine, job, {KIND: handler_for(app_engine, store, a_small_world())})
    assert spy.seen, "the model must have been called (no rule settled this mail)"
    everything = [*all_values(COMPANY_IDS), *KNOWN_VALUES, *REASON_VALUES]
    assert leaks(spy.sent, everything) == []
    assert leaks(caplog.text, everything) == []
    assert [r.message_id for r in links(owner_engine, person.tenant_id)] == [message]
    for table, dump in sweep(owner_engine, person.tenant_id).items():
        assert leaks(dump, everything) == [], f"raw value stored in {table}"


# ---- clean mail is not changed -----------------------------------------------------------------


def test_a_clean_company_mail_reaches_the_model_exactly_as_written(
    app_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    _, account = admin
    feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    spy = Spy(fixed=PARCEL_ANSWER)
    while run_once(app_engine, {"classify": classify_handler(app_engine, store, spy.client())}):
        pass
    user = spy.seen[0][1]["content"]
    assert "Parcel never came" in user
    assert "Hello, my parcel for order 88231 never arrived. Please look into it." in user
    assert "[NAME]" not in user and "***" not in user  # sender "Ravi Kumar" is not in the text


# ---- staff-typed correction reasons -------------------------------------------------------------


def test_a_staff_typed_correction_reason_is_stored_masked_and_audit_omits_it(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    message = classified_parcel(app_engine, store, account)
    web = TestClient(app)
    sign_in_fully(web, person)
    typed = f"Mr {REASON_NAME} called from {REASON_PHONE}, mail {REASON_EMAIL}, angry"
    assert fix(web, message, "topic", "Complaints", typed).status_code == 204
    with owner_engine.connect() as c:
        saved = c.execute(
            text("select reason from corrections where inbound_message_id = :m"), {"m": message}
        ).scalar_one()
        detail = str(
            c.execute(
                text(
                    "select detail from audit_events where tenant_id = :t"
                    " and action = 'message.corrected'"
                ),
                {"t": person.tenant_id},
            ).scalar_one()
        )
    assert leaks(saved, REASON_VALUES) == [] and "angry" in saved
    assert leaks(detail, REASON_VALUES) == []
    assert leaks(sweep(owner_engine, person.tenant_id)["corrections"], REASON_VALUES) == []


def test_a_clean_correction_reason_is_stored_exactly_as_typed(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    message = classified_parcel(app_engine, store, account)
    web = TestClient(app)
    sign_in_fully(web, person)
    assert (
        fix(
            web, message, "topic", "Complaints", "Angry about order 88231 on 2026-12-14"
        ).status_code
        == 204
    )
    with owner_engine.connect() as c:
        saved = c.execute(
            text("select reason from corrections where inbound_message_id = :m"), {"m": message}
        ).scalar_one()
    assert saved == "Angry about order 88231 on 2026-12-14"


# keep imports used by type checkers honest
_ = (date, UTC, Callable)
