"""M4.4b fast tier without a database: fakes stand in for the session and the embedder."""

import json
import logging
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import numpy as np
import pytest

from zyrox.classify import fast
from zyrox.classify.fast import (
    FastModel,
    TrainReport,
    _common,
    _fit,
    _profile,
    _threshold,
    ensure_vector,
    load,
    train,
)
from zyrox.classify.service import decide

TENANT = uuid4()
MESSAGE = uuid4()


class FakeResult:
    def __init__(self, value: Any) -> None:
        self.value = value

    def one_or_none(self) -> Any:
        return self.value

    def scalar_one_or_none(self) -> Any:
        return self.value

    def scalar_one(self) -> Any:
        return self.value

    def all(self) -> Any:
        return self.value


class FakeSession:
    """Answers each statement by a marker found in its text; records what was written."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.writes: list[tuple[str, dict[str, Any]]] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> FakeResult:
        text = str(statement)
        if text.lstrip().lower().startswith("insert"):
            self.writes.append((text, params or {}))
            return FakeResult(None)
        for marker, value in self.answers.items():
            if marker in text:
                return FakeResult(value)
        return FakeResult(None)


def patch_sessions(monkeypatch: pytest.MonkeyPatch, *sessions: FakeSession) -> None:
    queue = list(sessions)

    @contextmanager
    def fake_tenant_session(_engine: object, _tenant: object) -> Any:
        yield queue.pop(0) if len(queue) > 1 else queue[0]

    monkeypatch.setattr(fast, "tenant_session", fake_tenant_session)


class FakeEmbedder:
    model = "bge-m3"

    def __init__(self, fail: Exception | None = None) -> None:
        self.fail = fail
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(texts)
        if self.fail is not None:
            raise self.fail
        return [[0.5, 0.25] for _ in texts]


# ---------- predict ----------

PROFILE = {
    "Delivery": {"intent": "DELIVERY_ISSUE", "action_level": "info_only"},
    "Billing": {"intent": "INVOICE_REQUEST", "action_level": "action_needed"},
    "Returns": {"intent": "RETURN_REQUEST", "action_level": None},
}


def model(**changes: Any) -> FastModel:
    base: dict[str, Any] = {
        "topics": ["Billing", "Delivery", "Returns"],
        "weights": np.array([[6.0, 0.0], [0.0, 6.0], [-6.0, -6.0]]),
        "intercepts": np.zeros(3),
        "threshold": 0.9,
        "blocked": frozenset(),
        "profile": PROFILE,
        "embedding_model": "bge-m3",
    }
    base.update(changes)
    return FastModel(**base)


def test_an_info_only_topic_above_the_threshold_is_answered() -> None:
    answer = model().predict([0.0, 1.0])
    assert answer is not None and answer[0] == "Delivery" and answer[1] > 0.9


def test_an_action_needed_profile_level_is_never_answered_by_the_fast_tier() -> None:
    assert model().predict([1.0, 0.0]) is None  # Billing is certain but needs a person/LLM


def test_a_blocked_topic_is_never_answered() -> None:
    assert model(blocked=frozenset({"Delivery"})).predict([0.0, 1.0]) is None


def test_a_topic_without_a_profile_entry_is_never_answered() -> None:
    assert model(profile={"Billing": PROFILE["Billing"]}).predict([0.0, 1.0]) is None


def test_a_profile_level_of_none_is_still_answerable() -> None:
    answer = model().predict([-1.0, -1.0])
    assert answer is not None and answer[0] == "Returns"


# ---------- threshold selection ----------


def test_threshold_is_the_lowest_level_where_answers_are_rarely_wrong() -> None:
    classes = np.array(["a", "b"])
    proba = np.array([[0.99, 0.01]] * 30 + [[0.91, 0.09]] * 2)
    y = np.array(["a"] * 30 + ["b"] * 2)  # the two 0.91 answers are wrong
    assert _threshold(proba, y, classes) == 0.92  # above 0.91 only the right answers remain


def test_threshold_starts_at_the_default_when_the_model_is_clean() -> None:
    proba = np.array([[0.97, 0.03]] * 10)
    assert _threshold(proba, np.array(["a"] * 10), np.array(["a", "b"])) == 0.90


def test_threshold_falls_back_to_the_maximum_when_nothing_is_safe() -> None:
    proba = np.array([[0.95, 0.05]] * 10)
    y = np.array(["b"] * 10)  # always wrong
    assert _threshold(proba, y, np.array(["a", "b"])) == fast.MAX_THRESHOLD


# ---------- _common / _profile ----------


def test_common_returns_the_most_frequent_value_and_ties_go_to_the_first_by_name() -> None:
    assert _common(["b", "a", "b"]) == "b"
    assert _common(["z", "a"]) == "a"
    assert _common([]) is None


def row(topic: str, intent: str | None, level: str | None) -> Any:
    return SimpleNamespace(topic=topic, intent=intent, action_level=level)


def test_profile_takes_the_most_common_intent_and_level_per_topic() -> None:
    rows = [
        row("Delivery", "DELIVERY_ISSUE", "info_only"),
        row("Delivery", "DELIVERY_ISSUE", "info_only"),
        row("Delivery", "OTHER", "action_needed"),
        row("Billing", "INVOICE_REQUEST", None),
    ]
    assert _profile(rows) == {
        "Billing": {"intent": "INVOICE_REQUEST", "action_level": None},
        "Delivery": {"intent": "DELIVERY_ISSUE", "action_level": "info_only"},
    }


def test_a_topic_whose_labels_never_had_an_intent_gets_no_profile() -> None:
    assert _profile([row("Unknown", None, None)]) == {}


# ---------- _fit ----------


def clusters(per_topic: int, topics: list[str]) -> tuple[Any, Any, dict[str, int]]:
    rng = np.random.default_rng(1)
    x, y = [], []
    for i, topic in enumerate(topics):
        centre = np.zeros(len(topics))
        centre[i] = 5.0
        for _ in range(per_topic):
            x.append(centre + rng.normal(0, 0.1, len(topics)))
            y.append(topic)
    return np.array(x), np.array(y), {t: per_topic for t in topics}


def softmax_answer(body: dict[str, Any], vector: list[float]) -> str:
    scores = np.array(body["weights"]) @ np.array(vector) + np.array(body["intercepts"])
    return str(body["topics"][int(scores.argmax())])


def test_fit_on_three_separable_topics_is_accurate_and_the_json_model_answers_like_it() -> None:
    topics = ["Billing", "Delivery", "Returns"]
    x, y, counts = clusters(10, topics)
    accuracy, threshold, body = _fit(x, y, counts, 0)
    assert accuracy == 1.0 and 0.90 <= threshold <= 0.99
    assert body["topics"] == topics
    json.dumps(body)  # plain JSON only
    assert softmax_answer(body, [0.0, 5.0, 0.0]) == "Delivery"


def test_fit_on_two_topics_turns_one_sigmoid_row_into_two_softmax_rows() -> None:
    x, y, counts = clusters(10, ["Billing", "Delivery"])
    accuracy, _, body = _fit(x, y, counts, 0)
    assert accuracy == 1.0 and len(body["weights"]) == 2 and len(body["intercepts"]) == 2
    assert softmax_answer(body, [5.0, 0.0]) == "Billing"
    assert softmax_answer(body, [0.0, 5.0]) == "Delivery"


def test_fit_never_uses_more_folds_than_the_thinnest_topic_has_examples() -> None:
    x, y, counts = clusters(2, ["Billing", "Delivery"])
    accuracy, _, _ = _fit(x, y, counts, 0)  # 2 examples each: 2 folds, must not raise
    assert 0.0 <= accuracy <= 1.0


# ---------- train (fake session) ----------


def label(
    topic: str,
    vec: list[float],
    *,
    intent: str | None = "OTHER",  # a valid company and personal intent, so load keeps the entry
    level: str | None = "info_only",
    needed: bool = False,
    emb: str = "bge-m3",
) -> Any:
    return SimpleNamespace(
        topic=topic,
        vec=json.dumps(vec),
        embedding_model=emb,
        intent=intent,
        action_level=level,
        needed_action=needed,
    )


def good_rows() -> list[Any]:
    rng = np.random.default_rng(2)
    rows = []
    for topic, centre in (("Billing", [5.0, 0.0]), ("Delivery", [0.0, 5.0])):
        for _ in range(30):
            rows.append(label(topic, list(np.array(centre) + rng.normal(0, 0.1, 2))))
    return rows


def run_train(
    monkeypatch: pytest.MonkeyPatch, rows: list[Any], version: int = 3
) -> tuple[TrainReport, FakeSession]:
    session = FakeSession({"distinct on": rows, "max(version)": version})
    patch_sessions(monkeypatch, session)
    return train(object(), TENANT, "company"), session  # type: ignore[arg-type]  # test fake


def test_train_with_enough_clean_labels_stores_an_active_model_at_the_next_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report, session = run_train(monkeypatch, good_rows())
    assert report.active and report.reason == "ready" and report.version == 3
    assert report.labelled == 60 and report.topics == {"Billing": 30, "Delivery": 30}
    ((_, params),) = session.writes
    stored = json.loads(params["model"])
    assert params["act"] is True and params["v"] == 3 and params["n"] == 60
    assert stored["embedding_model"] == "bge-m3" and stored["blocked"] == []
    assert set(stored["profile"]) == {"Billing", "Delivery"}


def test_train_with_too_few_labels_stores_an_inactive_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report, session = run_train(monkeypatch, good_rows()[:10], version=1)
    assert not report.active and report.reason.startswith("not enough labels (10 usable of 50)")
    assert report.accuracy == 0.0 and report.threshold == fast.DEFAULT_THRESHOLD
    ((_, params),) = session.writes
    assert params["act"] is False and json.loads(params["model"]) == {}
    assert json.loads(params["topics"]) == {}


def test_train_never_answers_a_topic_that_ever_needed_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = good_rows() + [label("Complaint", [1.0, 1.0], needed=True) for _ in range(5)]
    report, _ = run_train(monkeypatch, rows)
    assert "Complaint" not in report.topics
    assert "never answered, needed action: Complaint" in report.reason


def test_a_blocked_topic_with_no_other_usable_topic_leaves_the_model_inactive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [label("Billing", [1.0, 0.0], needed=True) for _ in range(60)]
    report, _ = run_train(monkeypatch, rows)
    assert not report.active and "not enough labels (0 usable of 50)" in report.reason


def test_train_leaves_out_topics_with_a_single_example(monkeypatch: pytest.MonkeyPatch) -> None:
    report, _ = run_train(monkeypatch, [*good_rows(), label("Rare", [3.0, 3.0])])
    assert report.active and "Rare" not in report.topics
    assert "left out, under 2 examples: Rare" in report.reason


def test_train_below_the_accuracy_bar_is_stored_inactive_with_the_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rng = np.random.default_rng(3)
    rows = [
        label(topic, list(rng.normal(0, 1, 2)))
        for topic in ("Billing", "Delivery")
        for _ in range(30)
    ]  # same noise for both topics: nothing to learn
    report, session = run_train(monkeypatch, rows)
    assert not report.active and "is below 0.95" in report.reason
    ((_, params),) = session.writes
    assert params["act"] is False and json.loads(params["topics"]) == {}


def clustered(emb: str, dims: int, per_topic: int = 30) -> list[Any]:
    rng = np.random.default_rng(len(emb) + dims)
    rows = []
    for index, topic in enumerate(("Billing", "Delivery")):
        centre = np.zeros(dims)
        centre[index] = 5.0
        rows += [
            label(topic, list(centre + rng.normal(0, 0.1, dims)), emb=emb) for _ in range(per_topic)
        ]
    return rows


def test_training_uses_only_the_embedding_model_with_more_labels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [*clustered("big-model", 2), *clustered("small-model", 3, per_topic=5)]
    report, session = run_train(monkeypatch, rows)
    stored = json.loads(session.writes[0][1]["model"])
    assert report.active and stored["embedding_model"] == "big-model"
    assert all(len(w) == 2 for w in stored["weights"])  # the 3-wide vectors were not used
    assert session.writes[0][1]["n"] == 60 and report.topics == {"Billing": 30, "Delivery": 30}
    assert report.labelled == 70  # every row read
    assert "left out, made by another embedding model: 10" in report.reason


def test_equal_counts_of_two_embedding_models_go_to_the_first_by_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [*clustered("b-model", 2), *clustered("a-model", 3)]
    report, session = run_train(monkeypatch, rows)
    stored = json.loads(session.writes[0][1]["model"])
    assert stored["embedding_model"] == "a-model"
    assert all(len(w) == 3 for w in stored["weights"])
    assert "left out, made by another embedding model: 60" in report.reason


def test_a_blocked_topic_with_one_example_stays_blocked_and_is_not_learned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [*good_rows(), label("Rare", [3.0, 3.0], needed=True)]
    report, session = run_train(monkeypatch, rows)
    stored = json.loads(session.writes[0][1]["model"])
    assert report.active and "Rare" not in report.topics
    assert "Rare" in stored["blocked"]  # decision log: still never answered by the fast tier
    assert "Rare" not in stored["topics"]  # not a class of the fit
    assert "still blocked" in report.reason and "Rare" in report.reason


def test_a_blocked_topic_with_one_example_sends_its_mail_to_the_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [*good_rows(), label("Rare", [3.0, 3.0], needed=True)]
    _, session = run_train(monkeypatch, rows)
    stored = json.loads(session.writes[0][1]["model"])
    row = SimpleNamespace(threshold=0.9, model=json.dumps(stored))
    loaded = load(FakeSession({"from fast_models": row}), "company")  # type: ignore[arg-type]  # test fake
    assert loaded is not None and "Rare" in loaded.blocked and "Rare" not in loaded.topics
    assert "Rare" not in loaded.profile  # no entry: the fast tier cannot answer it, the LLM does


def test_train_records_the_most_common_embedding_model(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = good_rows()
    rows[0] = label("Billing", [5.0, 0.0], emb="old-model")
    _, session = run_train(monkeypatch, rows)
    assert json.loads(session.writes[0][1]["model"])["embedding_model"] == "bge-m3"


# ---------- load ----------


def stored_row(threshold: float = 0.93, **body: Any) -> Any:
    base = {
        "topics": ["Billing", "Delivery"],
        "weights": [[1.0, 0.0], [0.0, 1.0]],
        "intercepts": [0.0, 0.0],
        "profile": {"Delivery": {"intent": "DELIVERY_ISSUE", "action_level": "info_only"}},
        "blocked": ["Billing"],
        "embedding_model": "bge-m3",
    }
    base.update(body)
    return SimpleNamespace(threshold=threshold, model=json.dumps(base))


def test_load_builds_a_model_from_the_stored_row() -> None:
    loaded = load(FakeSession({"from fast_models": stored_row()}), "company")  # type: ignore[arg-type]  # test fake
    assert loaded is not None
    assert loaded.topics == ["Billing", "Delivery"] and loaded.threshold == 0.93
    assert loaded.blocked == frozenset({"Billing"}) and loaded.embedding_model == "bge-m3"
    answer = loaded.predict([0.0, 9.0])
    assert answer is not None and answer[0] == "Delivery" and answer[1] > 0.99


def test_load_asks_for_the_newest_active_version_of_the_mailbox_type() -> None:
    seen: dict[str, Any] = {}

    class Spy:
        def execute(self, statement: Any, params: dict[str, Any]) -> FakeResult:
            seen["sql"], seen["params"] = str(statement), params
            return FakeResult(None)

    assert load(Spy(), "personal") is None  # type: ignore[arg-type]  # test fake
    assert "and active order by version desc limit 1" in seen["sql"]
    assert seen["params"] == {"mt": "personal"}


def test_load_returns_none_when_there_is_no_active_model() -> None:
    assert load(FakeSession({}), "company") is None  # type: ignore[arg-type]  # test fake


def test_load_returns_none_for_a_4a_model_without_a_profile() -> None:
    old = SimpleNamespace(
        threshold=0.9,
        model=json.dumps({"topics": ["A"], "weights": [[1.0]], "intercepts": [0.0]}),
    )
    assert load(FakeSession({"from fast_models": old}), "company") is None  # type: ignore[arg-type]  # test fake


def load_row(row: Any, mailbox_type: str = "company") -> FastModel | None:
    return load(FakeSession({"from fast_models": row}), mailbox_type)  # type: ignore[arg-type]  # test fake


def test_load_returns_none_for_a_row_with_only_a_profile() -> None:
    assert load_row(SimpleNamespace(threshold=0.9, model=json.dumps({"profile": {}}))) is None


def broken_rows() -> dict[str, Any]:
    def changed(**body: Any) -> Any:
        row = stored_row()
        merged = {**json.loads(row.model), **body}
        for key in [k for k, v in body.items() if v is _MISSING]:
            del merged[key]
        row.model = json.dumps(merged)
        return row

    non_numeric = stored_row()
    non_numeric.threshold = "high"
    return {
        "invalid json": SimpleNamespace(threshold=0.9, model="{not json"),
        "topics missing": changed(topics=_MISSING),
        "weights missing": changed(weights=_MISSING),
        "intercepts missing": changed(intercepts=_MISSING),
        "topics not a list": changed(topics=5),
        "weights not a list": changed(weights="abc"),
        "weights too few rows": changed(weights=[[1.0, 0.0]]),
        "weights too wide rows ragged": changed(weights=[[1.0, 0.0], [0.0]]),
        "intercepts wrong length": changed(intercepts=[0.0]),
        "non-numeric threshold": non_numeric,
        "profile not a dict": changed(profile=["Delivery"]),
    }


_MISSING = object()


@pytest.mark.parametrize("name", sorted(broken_rows()))
def test_load_returns_none_and_never_raises_for_a_malformed_row(name: str) -> None:
    assert load_row(broken_rows()[name]) is None


def test_a_malformed_row_logs_the_mailbox_and_a_reason_word_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    row = stored_row(weights="SECRET-MARKER-TEXT")
    with caplog.at_level(logging.WARNING, logger="zyrox.classify.fast"):
        assert load_row(row, "personal") is None
    assert "fast model unusable" in caplog.text and "personal" in caplog.text
    assert "SECRET-MARKER-TEXT" not in caplog.text and "Delivery" not in caplog.text


def two_topic_row(profile: dict[str, Any]) -> Any:
    return stored_row(
        topics=["Billing", "Delivery"],
        profile=profile,
        blocked=[],
    )


GOOD = {"intent": "DELIVERY_ISSUE", "action_level": "info_only"}


@pytest.mark.parametrize(
    "bad",
    [
        {"intent": "NOT_AN_INTENT", "action_level": "info_only"},
        {"intent": "DELIVERY_ISSUE", "action_level": "very_urgent"},
        {"intent": "DELIVERY_ISSUE", "action_level": None},
    ],
)
def test_a_profile_entry_with_an_unknown_intent_or_level_is_dropped(bad: dict[str, Any]) -> None:
    loaded = load_row(two_topic_row({"Delivery": GOOD, "Billing": bad}))
    assert loaded is not None
    answer = loaded.predict([0.0, 9.0])
    assert answer is not None and answer[0] == "Delivery"
    assert loaded.predict([9.0, 0.0]) is None  # Billing lost its entry: goes to the LLM


def test_an_intent_of_the_other_mailbox_type_is_dropped() -> None:
    other = {"intent": "NEEDS_REPLY", "action_level": "info_only"}
    row = two_topic_row({"Delivery": GOOD, "Billing": other})
    loaded = load_row(row, "company")
    assert loaded is not None and loaded.predict([9.0, 0.0]) is None


def test_a_model_whose_entries_are_all_invalid_is_not_loaded() -> None:
    row = two_topic_row({"Delivery": {"intent": "NOPE", "action_level": "info_only"}})
    assert load_row(row) is None


def test_load_defaults_blocked_and_embedding_model_when_absent() -> None:
    plain = stored_row()
    body = json.loads(plain.model)
    del body["blocked"], body["embedding_model"]
    plain.model = json.dumps(body)
    loaded = load(FakeSession({"from fast_models": plain}), "company")  # type: ignore[arg-type]  # test fake
    assert loaded is not None and loaded.blocked == frozenset() and loaded.embedding_model == ""


# ---------- ensure_vector ----------


def test_ensure_vector_returns_the_stored_embedding_without_calling_the_embedder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_sessions(monkeypatch, FakeSession({"email_embeddings": "[0.1, 0.2]"}))
    embedder = FakeEmbedder()
    assert ensure_vector(object(), embedder, TENANT, MESSAGE, "hello") == [0.1, 0.2]  # type: ignore[arg-type]  # test fake
    assert embedder.calls == []


def test_ensure_vector_embeds_truncated_text_and_stores_numbers_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reader, writer = FakeSession({}), FakeSession({})
    patch_sessions(monkeypatch, reader, writer)
    embedder = FakeEmbedder()
    vector = ensure_vector(
        object(),  # type: ignore[arg-type]  # test fake
        embedder,  # type: ignore[arg-type]  # test fake
        TENANT,
        MESSAGE,
        "x" * (fast.MAX_TEXT_CHARS + 50),
    )
    assert vector == [0.5, 0.25]
    assert embedder.calls == [["x" * fast.MAX_TEXT_CHARS]]
    ((_, params),) = writer.writes
    assert params["v"] == "[0.5,0.25]" and params["model"] == "bge-m3"
    assert params["m"] == MESSAGE and params["t"] == TENANT


def test_an_embedder_failure_returns_none_and_logs_only_the_exception_class(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    patch_sessions(monkeypatch, FakeSession({}))
    embedder = FakeEmbedder(fail=TimeoutError("secret body text from jane@customer.example"))
    with caplog.at_level(logging.WARNING, logger="zyrox.classify.fast"):
        assert ensure_vector(object(), embedder, TENANT, MESSAGE, "hi") is None  # type: ignore[arg-type]  # test fake
    assert "reason=TimeoutError" in caplog.text
    assert "secret" not in caplog.text and "customer.example" not in caplog.text


# ---------- the service decision (decide) with a fast model ----------


class ExplodingLlm:
    model = "never"

    def __getattr__(self, name: str) -> Any:
        raise AssertionError("the LLM must not be asked when the fast tier answers")


def ask(fast_model: FastModel | None, vector: list[float] | None, topics: list[str]) -> Any:
    return decide(
        "Where is my parcel",
        "It has not turned up for a week",
        topics,
        "Acme Shop",
        ExplodingLlm(),  # type: ignore[arg-type]  # test fake
        final_attempt=False,
        fast=fast_model,
        vector=vector,
    )


def test_decide_uses_the_fast_model_when_it_is_sure_and_never_asks_the_llm() -> None:
    d = ask(model(), [0.0, 1.0], ["Billing", "Delivery", "Returns"])
    assert d.topic == "Delivery" and d.method == "ml" and d.intent == "DELIVERY_ISSUE"
    assert d.action_level == "info_only"


def test_decide_skips_a_fast_answer_for_a_topic_that_is_no_longer_configured() -> None:
    with pytest.raises(AssertionError):  # falls through to the LLM
        ask(model(), [0.0, 1.0], ["Billing", "Returns"])


def test_decide_sends_an_action_needed_topic_to_the_llm() -> None:
    with pytest.raises(AssertionError):
        ask(model(), [1.0, 0.0], ["Billing", "Delivery", "Returns"])


def test_decide_without_a_vector_goes_to_the_llm() -> None:
    with pytest.raises(AssertionError):
        ask(model(), None, ["Billing", "Delivery", "Returns"])
