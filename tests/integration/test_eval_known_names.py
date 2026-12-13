# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""RED-AUDIT PR c follow-up: the eval path hides the sender name exactly as production does.

Interface the coder must match:
- `evaluate` reads `inbound_messages.from_name` and passes
  `known_names=known_names_from(from_name)` to `decide` (module `zyrox.classify.known_names`).
- The classify handler, the assist handler and `evaluate` all use that one helper, so a
  whitespace-only or missing `from_name` passes no known names in any of them.
Invented names, reserved domains, fake model only.
"""

import json
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from tests.integration.fast_helpers import user_of
from tests.integration.test_classify import (
    Admin,
    admin,  # noqa: F401  (fixture)
    api_uses_the_test_bucket,  # noqa: F401  (autouse fixture)
    classify_all,
    feed_raw,
    make_personal,
)
from tests.integration.test_fast_retrain_eval import labelled
from tests.pii_helpers import text_of
from zyrox.classify import evaluation, service
from zyrox.classify import make_handler as classify_handler
from zyrox.classify.assist import make_handler as assist_handler
from zyrox.classify.evaluation import evaluate
from zyrox.common.storage import ObjectStore
from zyrox.llm import FakeBackend, LlmClient, get_client
from zyrox.queue import run_once

SENDER = "Leela Menon"
BODY = text_of("name-known-sender-01")  # the sender's name twice, no cue word near it
ANSWER = json.dumps(
    {
        "action_level": "action_needed",
        "topic": "Other",
        "intent": "OTHER",
        "order_id": None,
        "reason": "Invented reason",
    }
)
ASSIST_ANSWER = json.dumps(
    {"summary": "a\nb", "why_it_matters": "w", "due_date": None, "draft_reply": "ok"}
)


class Spy:
    def __init__(self) -> None:
        self.seen: list[list[dict[str, str]]] = []

    def respond(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        self.seen.append(messages)
        return ASSIST_ANSWER if "draft_reply" in schema.get("properties", {}) else ANSWER

    def client(self) -> LlmClient:
        return get_client(fake=FakeBackend(self.respond))

    @property
    def sent(self) -> str:
        return "\n".join(m["content"] for call in self.seen for m in call)


def labelled_mail(
    owner: Engine,
    store: ObjectStore,
    admin: Admin,
    from_name: str | None,
    *,
    body: str = BODY,
    subject: str = "Parcel",
) -> None:
    """A personal-mailbox message with a stored body, a sender name and a topic label."""
    message = labelled(owner, admin, subject=subject, first_ai="Other", truth="Other")
    make_personal(owner, admin[1])
    key = f"text/{uuid4().hex}"
    store.put(key, json.dumps({"reply": body}).encode())
    with owner.begin() as c:
        c.execute(
            text("update inbound_messages set from_name = :n, text_ref = :k where id = :m"),
            {"n": from_name, "k": key, "m": message},
        )


def capture_known_names(monkeypatch: pytest.MonkeyPatch, module: Any, target: str) -> list[Any]:
    """Wrap `module.target` so every call's `known_names` is recorded; the real one still runs."""
    calls: list[Any] = []
    real: Callable[..., Any] = getattr(module, target)

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs.get("known_names"))
        return real(*args, **kwargs)

    monkeypatch.setattr(module, target, wrapper)
    return calls


# ---- the eval path ----------------------------------------------------------------------------


def test_the_eval_hides_the_sender_name_even_without_a_cue_word(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    labelled_mail(owner_engine, store, admin, SENDER)
    spy = Spy()
    report = evaluate(app_engine, store, spy.client(), admin[0].tenant_id, use_fast=False)
    assert report.labelled == 1 and spy.seen, "the model must have been asked"
    assert SENDER not in spy.sent and SENDER.lower() not in spy.sent
    assert "[NAME]" in spy.sent


def test_the_eval_hides_a_sender_name_that_has_spaces_around_it(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    labelled_mail(owner_engine, store, admin, f"  {SENDER}  ")
    spy = Spy()
    evaluate(app_engine, store, spy.client(), admin[0].tenant_id, use_fast=False)
    assert SENDER not in spy.sent and SENDER.lower() not in spy.sent


def test_the_eval_passes_the_stripped_name_to_decide(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    labelled_mail(owner_engine, store, admin, f" {SENDER} ")
    calls = capture_known_names(monkeypatch, evaluation, "decide")
    evaluate(app_engine, store, Spy().client(), admin[0].tenant_id, use_fast=False)
    assert [list(c) for c in calls] == [[SENDER]]


@pytest.mark.parametrize("from_name", [None, "", "   ", "\t \n"])
def test_the_eval_passes_no_known_names_for_a_missing_or_blank_sender_name(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    monkeypatch: pytest.MonkeyPatch,
    from_name: str | None,
) -> None:
    labelled_mail(owner_engine, store, admin, from_name)
    calls = capture_known_names(monkeypatch, evaluation, "decide")
    evaluate(app_engine, store, Spy().client(), admin[0].tenant_id, use_fast=False)
    assert len(calls) == 1 and list(calls[0] or []) == []


# ---- parity with the classify handler ----------------------------------------------------------


def test_the_eval_sends_the_model_the_same_prompt_as_the_classify_handler(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    make_personal(owner_engine, account)
    raw = (
        f"From: {SENDER} <leela.menon@mail.example.test>\r\nTo: support@acme.example\r\n"
        f"Subject: Parcel\r\nMessage-ID: <parity-{uuid4().hex}@example.test>\r\n"
        "MIME-Version: 1.0\r\nContent-Type: text/plain; charset=utf-8\r\n"
        f"Content-Transfer-Encoding: 8bit\r\n\r\n{BODY}\r\n"
    ).encode()
    message = feed_raw(app_engine, store, account, raw)

    production = Spy()
    classify_all(app_engine, store, production.client())
    assert production.seen, "the classify handler must have asked the model"

    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into corrections (tenant_id, inbound_message_id, user_id, field,"
                " old_value, new_value, reason) values (:t, :m, :u, 'topic', 'Other', 'Other',"
                " 'invented reason')"
            ),
            {"t": person.tenant_id, "m": message, "u": user_of(owner_engine, person.tenant_id)},
        )
    evaluated = Spy()
    report = evaluate(app_engine, store, evaluated.client(), person.tenant_id, use_fast=False)
    assert report.labelled == 1 and evaluated.seen

    assert evaluated.seen[0] == production.seen[0]
    assert SENDER not in evaluated.sent and "[NAME]" in evaluated.sent


# ---- classify and assist share the rule --------------------------------------------------------


def blank_sender_mail(app_engine: Engine, owner: Engine, store: ObjectStore, account: Any) -> UUID:
    make_personal(owner, account)
    raw = (
        "From: Someone <blank.sender@mail.example.test>\r\nTo: support@acme.example\r\n"
        f"Subject: Parcel\r\nMessage-ID: <blank-{uuid4().hex}@example.test>\r\n"
        "MIME-Version: 1.0\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nPlease pay today.\r\n"
    ).encode()
    message = feed_raw(app_engine, store, account, raw)
    with owner.begin() as c:
        c.execute(
            text("update inbound_messages set from_name = '   ' where id = :m"), {"m": message}
        )
    return message


def run_both(app_engine: Engine, store: ObjectStore) -> None:
    client = Spy().client()
    handlers = {
        "classify": classify_handler(app_engine, store, client),
        "assist": assist_handler(app_engine, store, client),
    }
    while run_once(app_engine, handlers):
        pass


def test_classify_treats_a_whitespace_only_sender_name_as_no_known_names(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blank_sender_mail(app_engine, owner_engine, store, admin[1])
    calls = capture_known_names(monkeypatch, service, "decide")
    run_both(app_engine, store)
    assert len(calls) == 1 and list(calls[0] or []) == []


def test_assist_treats_a_whitespace_only_sender_name_as_no_known_names(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from zyrox.classify import assist

    blank_sender_mail(app_engine, owner_engine, store, admin[1])
    calls = capture_known_names(monkeypatch, assist, "write_notes")
    run_both(app_engine, store)
    assert len(calls) == 1, "the assist job must have run"
    assert list(calls[0] or []) == []


def test_assist_passes_the_stripped_sender_name(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from zyrox.classify import assist

    message = blank_sender_mail(app_engine, owner_engine, store, admin[1])
    with owner_engine.begin() as c:
        c.execute(
            text("update inbound_messages set from_name = '  Leela Menon  ' where id = :m"),
            {"m": message},
        )
    calls = capture_known_names(monkeypatch, assist, "write_notes")
    run_both(app_engine, store)
    assert [list(c) for c in calls] == [[SENDER]]
