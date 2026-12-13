"""The classify handler hands the fast model to `decide` only when the embedder matches (no DB).

Everything the handler touches (session, topics, vector, decide) is replaced by a fake, so this
runs in CI where no database exists.
"""

import json
import logging
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import numpy as np
import pytest

from zyrox.classify import service
from zyrox.classify.fast import FastModel
from zyrox.classify.service import Decision, make_handler
from zyrox.queue import Job

SUBJECT = "Invented subject about a lost parcel"
BODY = "Invented body words for the handler test"
VECTOR = [0.5, 0.25]


class FakeResult:
    def __init__(self, value: Any) -> None:
        self.value = value

    def one_or_none(self) -> Any:
        return self.value

    def scalar_one(self) -> Any:
        return self.value

    def scalar_one_or_none(self) -> Any:
        return self.value


class FakeSession:
    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> FakeResult:
        text = str(statement)
        if "from inbound_messages" in text:
            return FakeResult(
                SimpleNamespace(
                    state="ready",
                    subject=SUBJECT,
                    text_ref="body-ref",
                    from_name="Sender Example",
                    done=None,
                    mailbox_type="company",
                )
            )
        if "select name from tenants" in text:
            return FakeResult("Acme Shop")
        return FakeResult(uuid4())  # the insert into classifications


class FakeStore:
    def get(self, _ref: str) -> bytes:
        return json.dumps({"reply": BODY}).encode()


class FakeEmbedder:
    def __init__(self, name: str | None) -> None:
        if name is not None:
            self.model = name


def fast_model(embedding_model: str = "bge-m3") -> FastModel:
    return FastModel(
        ["Delivery"],
        np.array([[1.0, 0.0]]),
        np.zeros(1),
        0.9,
        frozenset(),
        {"Delivery": {"intent": "DELIVERY_ISSUE", "action_level": "info_only"}},
        embedding_model,
    )


class Spy:
    """Records what the handler passes on."""

    def __init__(self) -> None:
        self.decide_calls: list[dict[str, Any]] = []
        self.load_calls = 0
        self.loaded = fast_model()


def wire(monkeypatch: pytest.MonkeyPatch, spy: Spy) -> None:
    @contextmanager
    def tenant_session(_engine: object, _tenant: object) -> Any:
        yield FakeSession()

    def load_fast(_session: object, _mailbox: str) -> FastModel:
        spy.load_calls += 1
        return spy.loaded

    def decide(*_args: Any, **kwargs: Any) -> Decision:
        spy.decide_calls.append(kwargs)
        return Decision("Delivery", "DELIVERY_ISSUE", 1.0, "ml", "fake", action_level="info_only")

    monkeypatch.setattr(service, "tenant_session", tenant_session)
    monkeypatch.setattr(service, "ensure_topics", lambda *_a, **_k: ["Delivery"])
    monkeypatch.setattr(service, "descriptions", lambda *_a, **_k: {})
    monkeypatch.setattr(service, "load_fast", load_fast)
    monkeypatch.setattr(service, "ensure_vector", lambda *_a, **_k: list(VECTOR))
    monkeypatch.setattr(service, "decide", decide)
    monkeypatch.setattr(service, "trace_calls", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "record_system_event", lambda *_a, **_k: None)


def run(embedder: object | None, spy: Spy) -> None:
    handler = make_handler(
        object(),  # type: ignore[arg-type]  # test fake
        FakeStore(),  # type: ignore[arg-type]  # test fake
        SimpleNamespace(model="fake-llm"),  # type: ignore[arg-type]  # test fake
        embedder=embedder,  # type: ignore[arg-type]  # test fake
    )
    handler(None, Job(0, uuid4(), "classify", {"message_id": str(uuid4())}, 1, 3))  # type: ignore[arg-type]  # test fake


def test_a_fast_model_from_another_embedding_model_is_not_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = Spy()
    wire(monkeypatch, spy)
    run(FakeEmbedder("another-embedder"), spy)
    (call,) = spy.decide_calls
    assert call["fast"] is None and call["vector"] == VECTOR


def test_a_fast_model_from_the_same_embedding_model_is_handed_to_decide(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = Spy()
    wire(monkeypatch, spy)
    run(FakeEmbedder("bge-m3"), spy)
    (call,) = spy.decide_calls
    assert call["fast"] is spy.loaded and call["vector"] == VECTOR


def test_without_an_embedder_the_fast_model_is_never_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = Spy()
    wire(monkeypatch, spy)
    run(None, spy)
    (call,) = spy.decide_calls
    assert spy.load_calls == 0 and call["fast"] is None and call["vector"] is None


def test_an_embedder_without_a_model_name_matches_a_model_with_an_empty_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Documents the current rule: a missing name reads as "" and "" equals "".
    spy = Spy()
    spy.loaded = fast_model("")
    wire(monkeypatch, spy)
    run(FakeEmbedder(None), spy)
    (call,) = spy.decide_calls
    assert call["fast"] is spy.loaded


def test_an_embedder_without_a_model_name_does_not_match_a_named_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = Spy()
    wire(monkeypatch, spy)
    run(FakeEmbedder(None), spy)
    (call,) = spy.decide_calls
    assert call["fast"] is None


def test_no_mail_text_reaches_the_logs(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    spy = Spy()
    wire(monkeypatch, spy)
    with caplog.at_level(logging.DEBUG):
        run(FakeEmbedder("another-embedder"), spy)
    assert SUBJECT not in caplog.text and BODY not in caplog.text
    assert "parcel" not in caplog.text
