"""M4.4c without a database: the retrain job, its queueing, `load` hardening, the report text.

Fakes stand in for the session and the queue, so this runs in CI where no database exists.
Invented data only.
"""

import json
import logging
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from apps.worker.handlers import build_handlers
from tests.integration.fast_route_helpers import crafted_model
from zyrox.classify import corrections, fast
from zyrox.classify.evaluation import Report, format_report
from zyrox.classify.fast import TrainReport, load
from zyrox.queue import Job, PermanentError

TENANT = uuid4()
OPTIMISTIC = "note: ml accuracy is optimistic (the model saw these messages)"


def job(payload: dict[str, Any]) -> Job:
    return Job(1, TENANT, "train_fast_tier", payload, 1, 5)


# ---------------------------------------------------------------- the job handler


class TrainSpy:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, Any, str]] = []

    def __call__(self, engine: Any, tenant: Any, mailbox_type: str, **_: Any) -> TrainReport:
        self.calls.append((engine, tenant, mailbox_type))
        return TrainReport(0, {}, 0.0, 0.9, False, "not enough labels", 1)


@pytest.mark.parametrize("mailbox_type", ["company", "personal"])
def test_the_handler_trains_the_jobs_tenant_and_mailbox_type(
    monkeypatch: pytest.MonkeyPatch, mailbox_type: str
) -> None:
    spy = TrainSpy()
    monkeypatch.setattr(fast, "train", spy)
    engine = object()
    fast.make_handler(engine)(None, job({"mailbox_type": mailbox_type}))  # type: ignore[arg-type]  # fakes
    assert spy.calls == [(engine, TENANT, mailbox_type)]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"mailbox_type": "work"},
        {"mailbox_type": None},
        {"mailbox_type": 7},
        {"mailbox_type": ""},
    ],
)
def test_a_missing_or_unknown_mailbox_type_is_a_permanent_error_and_trains_nothing(
    monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any]
) -> None:
    spy = TrainSpy()
    monkeypatch.setattr(fast, "train", spy)
    with pytest.raises(PermanentError):
        fast.make_handler(object())(None, job(payload))  # type: ignore[arg-type]  # fakes
    assert spy.calls == []


def test_the_worker_registers_the_train_fast_tier_job() -> None:
    handlers = build_handlers(
        object(),  # type: ignore[arg-type]  # fake engine
        object(),  # type: ignore[arg-type]  # fake store
        SimpleNamespace(model="fake"),  # type: ignore[arg-type]  # fake model client
        SimpleNamespace(model="fake"),
    )
    assert "train_fast_tier" in handlers
    assert callable(handlers["train_fast_tier"])


# ---------------------------------------------------------------- queueing from corrections


class Result:
    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar_one_or_none(self) -> Any:
        return self.value

    def one_or_none(self) -> Any:
        return self.value


class CorrectionSession:
    """One 'company' message, classified Delivery / DELIVERY_ISSUE."""

    def __init__(self, mailbox: str | None = "company", classified: bool = True) -> None:
        self.mailbox = mailbox
        self.classified = classified

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Result:
        sql = str(statement)
        if "from inbound_messages" in sql:
            return Result(self.mailbox)
        if "from classifications" in sql:
            row = SimpleNamespace(topic="Delivery", intent="DELIVERY_ISSUE")
            return Result(row if self.classified else None)
        return Result(None)


class QueueSpy:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def __call__(self, *args: Any, **kwargs: Any) -> int:
        self.calls.append((args, kwargs))
        return 1


@pytest.fixture
def queue(monkeypatch: pytest.MonkeyPatch) -> QueueSpy:
    spy = QueueSpy()
    monkeypatch.setattr(corrections, "enqueue", spy)
    monkeypatch.setattr(corrections, "ensure_topics", lambda *_a, **_k: ["Delivery", "Billing"])
    return spy


def correct(session: CorrectionSession, field: str, value: str, reason: str) -> str:
    return corrections.correct(
        session,  # type: ignore[arg-type]  # fake
        TENANT,
        uuid4(),
        uuid4(),
        field,  # type: ignore[arg-type]  # a plain str in the test
        value,
        reason,
    )


def test_a_topic_correction_queues_one_delayed_deduplicated_train_job(queue: QueueSpy) -> None:
    assert correct(CorrectionSession(), "topic", "Billing", "invented reason") == "ok"
    ((args, kwargs),) = queue.calls
    assert args[1] == "train_fast_tier"
    assert args[2] == {"mailbox_type": "company"}  # the mailbox type only, no mail text
    assert kwargs["dedupe_key"] == "company"
    assert kwargs["delay"] == timedelta(minutes=10)


def test_the_job_payload_for_a_personal_mailbox_names_that_mailbox(queue: QueueSpy) -> None:
    correct(CorrectionSession("personal"), "topic", "Billing", "invented reason")
    ((args, kwargs),) = queue.calls
    assert args[2] == {"mailbox_type": "personal"} and kwargs["dedupe_key"] == "personal"


def test_confirming_the_topic_also_queues_the_train_job(queue: QueueSpy) -> None:
    assert correct(CorrectionSession(), "topic", "Delivery", "") == "ok"
    assert len(queue.calls) == 1


@pytest.mark.parametrize(
    ("session", "field", "value", "reason", "outcome"),
    [
        (CorrectionSession(), "intent", "COMPLAINT", "invented reason", "ok"),
        (CorrectionSession(), "topic", "Billing", "", "bad_reason"),
        (CorrectionSession(), "topic", "Billing", "x" * 501, "bad_reason"),
        (CorrectionSession(), "topic", "No such topic", "invented reason", "unknown_value"),
        (CorrectionSession(mailbox=None), "topic", "Billing", "invented reason", "missing"),
        (
            CorrectionSession(classified=False),
            "topic",
            "Billing",
            "invented reason",
            "unclassified",
        ),
    ],
)
def test_intent_corrections_and_refused_corrections_queue_nothing(
    queue: QueueSpy,
    session: CorrectionSession,
    field: str,
    value: str,
    reason: str,
    outcome: str,
) -> None:
    assert correct(session, field, value, reason) == outcome
    assert queue.calls == []


# ---------------------------------------------------------------- load hardening


class Row:
    def __init__(self, threshold: float, model: dict[str, Any]) -> None:
        self.threshold = threshold
        self.model = json.dumps(model)  # NaN and Infinity are written as JSON extensions


class LoadSession:
    def __init__(self, row: Row) -> None:
        self.row = row

    def execute(self, *_: Any, **__: Any) -> Result:
        return Result(self.row)


def loaded(model: dict[str, Any], threshold: float = 0.9) -> Any:
    return load(LoadSession(Row(threshold, model)), "company")  # type: ignore[arg-type]  # fake


def test_a_well_formed_model_still_loads() -> None:
    got = loaded(crafted_model(blocked=["Billing"]))
    assert got is not None and got.blocked == frozenset({"Billing"})


@pytest.mark.parametrize("blocked", ["Billing", {"Billing": 1}, ["Billing", 3], [None], 5])
def test_a_model_whose_blocked_is_not_a_list_of_strings_is_unusable(
    blocked: Any, caplog: pytest.LogCaptureFixture
) -> None:
    body = dict(crafted_model())
    body["blocked"] = blocked
    with caplog.at_level(logging.WARNING, logger="zyrox.classify.fast"):
        assert loaded(body) is None
    assert "blocked_shape" in caplog.text


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("where", ["weights", "intercepts"])
def test_a_model_with_non_finite_numbers_is_unusable(
    bad: float, where: str, caplog: pytest.LogCaptureFixture
) -> None:
    body = dict(crafted_model())
    if where == "weights":
        rows = [list(r) for r in body["weights"]]  # type: ignore[attr-defined]  # a list of lists
        rows[0][0] = bad
        body["weights"] = rows
    else:
        body["intercepts"] = [bad, 0.0]
    with caplog.at_level(logging.WARNING, logger="zyrox.classify.fast"):
        assert loaded(body) is None
    assert "non_finite" in caplog.text


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_a_model_with_a_non_finite_threshold_is_unusable(bad: float) -> None:
    assert loaded(dict(crafted_model()), threshold=bad) is None


# ---------------------------------------------------------------- the report text


def lines_of(report: Report) -> list[str]:
    return format_report(report).splitlines()


def test_the_report_has_no_method_split_by_default() -> None:
    assert Report().by_method == {}


def test_the_report_prints_rule_ml_and_llm_separately_in_that_order() -> None:
    report = Report(
        labelled=19, correct=16, by_method={"llm": [5, 3], "ml": [10, 9], "rule": [4, 4]}
    )
    lines = lines_of(report)
    rule = lines.index("rule: 4 messages, 4 correct (100%)")
    ml = lines.index("ml: 10 messages, 9 correct (90%)")
    llm = lines.index("llm: 5 messages, 3 correct (60%)")
    assert rule < ml < llm


def test_methods_with_no_messages_are_not_printed() -> None:
    report = Report(labelled=3, correct=3, by_method={"rule": [0, 0], "llm": [3, 3]})
    text = format_report(report)
    assert "rule:" not in text and "llm: 3 messages, 3 correct (100%)" in text
    assert OPTIMISTIC not in text


def test_any_other_method_is_printed_after_the_three_known_ones() -> None:
    report = Report(
        labelled=7, correct=5, by_method={"unknown": [2, 1], "llm": [3, 3], "rule": [2, 1]}
    )
    lines = lines_of(report)
    assert lines.index("llm: 3 messages, 3 correct (100%)") < lines.index(
        "unknown: 2 messages, 1 correct (50%)"
    )


def test_the_optimistic_note_appears_exactly_when_ml_appears() -> None:
    with_ml = format_report(Report(labelled=1, correct=1, by_method={"ml": [1, 1]}))
    without = format_report(Report(labelled=1, correct=1, by_method={"llm": [1, 1]}))
    assert with_ml.count(OPTIMISTIC) == 1
    assert OPTIMISTIC not in without


def test_the_report_text_holds_counts_and_names_only() -> None:
    report = Report(labelled=2, correct=1, by_method={"ml": [2, 1]})
    text = format_report(report)
    assert "@" not in text and "Invented" not in text


def test_a_topic_correction_log_line_holds_no_mail_text(
    queue: QueueSpy, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        correct(CorrectionSession(), "topic", "Billing", "secret invented reason words")
    assert "secret invented reason words" not in caplog.text
