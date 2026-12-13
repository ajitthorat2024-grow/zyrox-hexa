"""M4.4c: the eval splits accuracy by method and uses stored vectors (no database).

A fake session answers each query by a marker in its text, so the real `load`, `stored_vector`
and `decide` run. Invented data only.
"""

import inspect
import json
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from scripts import classify_eval
from tests.integration.fast_route_helpers import crafted_model, vec
from zyrox.classify import evaluation
from zyrox.classify.evaluation import Report, evaluate
from zyrox.common.storage import ObjectStore
from zyrox.llm import FakeBackend, LlmClient, get_client

TENANT = uuid4()
TOPICS = ["Delivery", "Billing", "Refunds"]
ANSWER = json.dumps(
    {
        "action_level": "info_only",
        "topic": "Delivery",
        "intent": "DELIVERY_ISSUE",
        "order_id": None,
        "reason": "Invented reason",
    }
)


class Result:
    def __init__(self, value: Any) -> None:
        self.value = value

    def all(self) -> Any:
        return self.value

    def one_or_none(self) -> Any:
        return self.value

    def scalar_one(self) -> Any:
        return self.value

    def scalar(self) -> Any:
        return self.value

    def scalar_one_or_none(self) -> Any:
        return self.value


class Llm:
    def __init__(self) -> None:
        self.asked = 0

    def client(self) -> LlmClient:
        def reply(*_: object) -> str:
            self.asked += 1
            return ANSWER

        return get_client(fake=FakeBackend(reply))


class Store:
    def get(self, _ref: str) -> bytes:
        raise AssertionError("these messages have no stored body")


def message(
    *,
    truth: str = "Delivery",
    first_ai: str = "Delivery",
    subject: str = "Invented subject",
    method: str | None = "llm",
    embedding_model: str | None = "bge-m3",
) -> Any:
    return SimpleNamespace(
        id=uuid4(),
        truth=truth,
        first_ai=first_ai,
        subject=subject,
        from_name=None,
        text_ref=None,
        mailbox_type="company",
        method=method,
        embedding_model=embedding_model,
        model=embedding_model,  # whichever alias the query gives the stored embedding's model
    )


class Session:
    def __init__(
        self, rows: list[Any], model: dict[str, Any] | None, vector: list[float] | None
    ) -> None:
        self.rows, self.model, self.vector = rows, model, vector
        self.fast_model_reads = 0
        self.statements: list[str] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Result:
        sql = str(statement)
        self.statements.append(sql)
        if "from corrections" in sql:
            return Result(self.rows)
        if "from fast_models" in sql:
            self.fast_model_reads += 1
            if self.model is None:
                return Result(None)
            return Result(SimpleNamespace(threshold=0.9, model=json.dumps(self.model)))
        if "select embedding::text" in sql:
            return Result(None if self.vector is None else json.dumps(self.vector))
        if "select name from tenants" in sql:
            return Result("Acme Shop")
        raise AssertionError(f"unexpected statement: {sql[:60]}")


def run(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[Any],
    llm: Llm,
    *,
    model: dict[str, Any] | None = None,
    vector: list[float] | None = None,
    stored: bool = False,
    **options: Any,
) -> tuple[Report, Session]:
    session = Session(rows, model, vector)

    @contextmanager
    def tenant_session(_engine: object, _tenant: object) -> Any:
        yield session

    monkeypatch.setattr(evaluation, "tenant_session", tenant_session)
    monkeypatch.setattr(evaluation, "ensure_topics", lambda *_a, **_k: list(TOPICS))
    monkeypatch.setattr(evaluation, "descriptions", lambda *_a, **_k: {})
    report = evaluate(
        object(),  # type: ignore[arg-type]  # fake engine
        Store(),  # type: ignore[arg-type]  # fake store
        llm.client(),
        TENANT,
        stored=stored,
        **options,
    )
    return report, session


def sure_model() -> dict[str, Any]:
    return dict(crafted_model())


# ---------------------------------------------------------------- stored mode


def test_stored_mode_groups_by_the_stored_classification_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        message(method="ml"),
        message(method="ml"),
        message(method="llm", first_ai="Billing"),
        message(method="rule"),
        message(method=None),  # no classification row: counted under "unknown"
    ]
    llm = Llm()
    report, _ = run(monkeypatch, rows, llm, stored=True)
    assert report.by_method == {
        "ml": [2, 2],
        "llm": [1, 0],
        "rule": [1, 1],
        "unknown": [1, 1],
    }
    assert llm.asked == 0


# ---------------------------------------------------------------- live mode


def test_a_sure_mail_with_a_stored_vector_is_answered_by_ml_without_asking_the_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = Llm()
    report, _ = run(monkeypatch, [message()], llm, model=sure_model(), vector=vec(0))
    assert report.by_method == {"ml": [1, 1]}
    assert llm.asked == 0


def test_the_eval_has_no_embedder_so_it_can_never_call_one() -> None:
    assert "embedder" not in inspect.signature(evaluate).parameters


@pytest.mark.parametrize(
    "case",
    ["no_vector", "no_model", "other_embedding_model", "no_stored_model_name"],
)
def test_without_a_matching_vector_and_model_the_mail_goes_to_the_llm(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    llm = Llm()
    vector: list[float] | None = vec(0)
    model: dict[str, Any] | None = sure_model()
    row = message()
    if case == "no_vector":
        vector = None
    elif case == "no_model":
        model = None
    elif case == "other_embedding_model":
        row = message(embedding_model="another-embedder")
    else:
        row = message(embedding_model=None)
    report, _ = run(monkeypatch, [row], llm, model=model, vector=vector)
    assert set(report.by_method) == {"llm"} and report.by_method["llm"][0] == 1
    assert llm.asked == 1


def test_a_model_trained_by_another_embedding_model_is_not_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = Llm()
    other = dict(crafted_model(embedding_model="another-embedder"))
    report, _ = run(monkeypatch, [message()], llm, model=other, vector=vec(0))
    assert set(report.by_method) == {"llm"} and llm.asked == 1


def test_use_fast_false_sends_every_mail_to_the_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = Llm()
    report, _ = run(
        monkeypatch, [message(), message()], llm, model=sure_model(), vector=vec(0), use_fast=False
    )
    assert report.by_method == {"llm": [2, 2]} and llm.asked == 2


def test_rules_still_win_over_the_fast_model(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = Llm()
    row = message(truth="Refunds", subject="Where is my refund?")
    report, _ = run(monkeypatch, [row], llm, model=sure_model(), vector=vec(0))
    assert report.by_method == {"rule": [1, 1]} and llm.asked == 0


def test_a_topic_that_needs_action_never_takes_the_fast_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = Llm()
    risky = dict(
        crafted_model(
            profile={
                "Delivery": {"intent": "DELIVERY_ISSUE", "action_level": "action_needed"},
                "Billing": {"intent": "INVOICE_REQUEST", "action_level": "info_only"},
            }
        )
    )
    report, _ = run(monkeypatch, [message()], llm, model=risky, vector=vec(0))
    assert set(report.by_method) == {"llm"} and llm.asked == 1


def test_a_blocked_topic_never_takes_the_fast_path(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = Llm()
    blocked = dict(crafted_model(blocked=["Delivery"]))
    report, _ = run(monkeypatch, [message()], llm, model=blocked, vector=vec(0))
    assert set(report.by_method) == {"llm"} and llm.asked == 1


def test_the_overall_numbers_still_add_up_with_the_split(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = Llm()
    rows = [message(), message(truth="Billing")]  # the model says Delivery for both
    report, _ = run(monkeypatch, rows, llm, model=sure_model(), vector=vec(0))
    assert (report.labelled, report.correct) == (2, 1)
    assert report.by_method == {"ml": [2, 1]}


# ---------------------------------------------------------------- the script flag


def test_no_fast_flag_turns_the_fast_tier_off(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []

    def fake_evaluate(*_args: Any, **kwargs: Any) -> Report:
        seen.append(kwargs)
        return Report()

    class Connection:
        def __enter__(self) -> "Connection":
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def execute(self, *_: Any, **__: Any) -> Result:
            return Result(UUID(int=1))

    class Settings:
        migration_database_url = SimpleNamespace(get_secret_value=lambda: "postgresql://x")
        llm_mode = "fake"
        llm_model = "none"

    monkeypatch.setattr(classify_eval, "evaluate", fake_evaluate)
    monkeypatch.setattr(classify_eval, "get_settings", lambda: Settings())
    monkeypatch.setattr(
        classify_eval, "create_engine", lambda *_a, **_k: SimpleNamespace(connect=Connection)
    )
    monkeypatch.setattr(classify_eval, "make_engine", lambda: object())
    monkeypatch.setattr(ObjectStore, "from_settings", lambda _s: object())
    monkeypatch.setattr(classify_eval, "get_client", lambda _s=None: object())

    assert classify_eval.main([]) == 1  # no labelled mail in the fake report
    assert classify_eval.main(["--no-fast"]) == 1
    assert seen[0].get("use_fast", True) is True
    assert seen[1]["use_fast"] is False
