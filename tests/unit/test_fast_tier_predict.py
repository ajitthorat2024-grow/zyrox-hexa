"""M4.4b: FastModel.predict (pure maths, no database)."""

import dataclasses
import math

import numpy as np
import pytest

from zyrox.classify.fast import FastModel

PROFILE = {
    "Delivery": {"intent": "DELIVERY_ISSUE", "action_level": "info_only"},
    "Billing": {"intent": "INVOICE_REQUEST", "action_level": "info_only"},
}


def build(**changes: object) -> FastModel:
    base: dict[str, object] = {
        "topics": ["Billing", "Delivery"],
        "weights": np.array([[5.0, 0.0], [0.0, 5.0]]),
        "intercepts": np.array([0.0, 0.0]),
        "threshold": 0.9,
        "blocked": frozenset(),
        "profile": PROFILE,
        "embedding_model": "bge-m3",
    }
    base.update(changes)
    return FastModel(**base)  # type: ignore[arg-type]  # test fake


def test_predict_returns_the_top_topic_and_its_softmax_probability() -> None:
    answer = build().predict([0.0, 1.0])
    assert answer is not None
    topic, probability = answer
    assert topic == "Delivery"
    assert probability == pytest.approx(math.exp(5) / (math.exp(5) + 1))


def test_predict_returns_nothing_below_the_threshold() -> None:
    assert build(threshold=0.999).predict([0.0, 1.0]) is None
    assert build().predict([0.5, 0.5]) is None  # a coin toss between two topics


def test_predict_returns_nothing_when_the_top_topic_is_blocked_even_at_certainty() -> None:
    model = build(blocked=frozenset({"Delivery"}), weights=np.array([[0.0, 0.0], [0.0, 60.0]]))
    assert model.predict([0.0, 1.0]) is None


def test_a_blocked_second_choice_does_not_stop_a_confident_first_choice() -> None:
    model = build(blocked=frozenset({"Billing"}))
    assert model.predict([0.0, 1.0]) is not None


def test_predict_returns_nothing_when_the_topic_has_no_profile() -> None:
    assert build(profile={"Billing": PROFILE["Billing"]}).predict([0.0, 1.0]) is None


def test_predict_returns_nothing_when_the_topic_action_level_is_action_needed() -> None:
    profile = {**PROFILE, "Delivery": {"intent": "DELIVERY_ISSUE", "action_level": "action_needed"}}
    assert build(profile=profile).predict([0.0, 1.0]) is None


def test_a_topic_whose_profile_has_no_action_level_can_still_be_answered() -> None:
    profile = {**PROFILE, "Delivery": {"intent": "DELIVERY_ISSUE", "action_level": None}}
    assert build(profile=profile).predict([0.0, 1.0]) is not None


def test_a_model_is_frozen() -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        build().threshold = 0.5  # type: ignore[misc]  # frozen dataclass
