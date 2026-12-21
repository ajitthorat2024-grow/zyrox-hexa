"""PR 8: the pure mapper from a stored policy to the rules list the Settings screen shows.

`policy_to_topics(doc) -> list[TopicRule]` lives in `apps/api/policy_routes.py` (plan names the
route module; the file name follows the repo's `*_routes.py` pattern and is the QA default).
"""

from decimal import Decimal

from apps.api.policy_routes import policy_to_topics
from zyrox.policy.loader import PolicyDoc, TopicRule


def doc(**kw: object) -> PolicyDoc:
    base: dict[str, object] = {"version": 1, "currency": "INR"}
    return PolicyDoc.model_validate({**base, **kw})


def test_decimal_precision_is_kept_as_a_string() -> None:
    d = doc(topics={"Refunds": {"mode": "draft", "min_confidence": 0.8, "max_amount": "25000.50"}})
    (rule,) = policy_to_topics(d)
    assert rule.max_amount is not None
    assert rule.max_amount.amount == "25000.50" and rule.max_amount.currency == "INR"


def test_a_whole_amount_has_no_exponent_or_decimal_point() -> None:
    d = PolicyDoc(
        version=1,
        currency="INR",
        topics={"A": TopicRule(mode="draft", max_amount=Decimal("1E+5"))},
    )
    (rule,) = policy_to_topics(d)
    assert rule.max_amount is not None and rule.max_amount.amount == "100000"


def test_the_currency_comes_from_the_document() -> None:
    d = doc(currency="USD", topics={"A": {"mode": "draft", "max_amount": "10"}})
    (rule,) = policy_to_topics(d)
    assert rule.max_amount is not None and rule.max_amount.currency == "USD"


def test_order_is_file_order_then_sensitive_topics_and_is_stable() -> None:
    d = doc(
        sensitive_topics=["Zeta", "Alpha", "B"],
        topics={"B": {"mode": "draft"}, "A": {"mode": "person", "min_confidence": 0.4}},
    )
    first = [r.topic for r in policy_to_topics(d)]
    assert first == ["B", "A", "Zeta", "Alpha"]
    assert [r.topic for r in policy_to_topics(d)] == first


def test_sensitive_topics_become_person_rules_with_no_amount() -> None:
    (rule,) = policy_to_topics(doc(sensitive_topics=["Complaints"]))
    assert (rule.topic, rule.mode, rule.min_confidence, rule.max_amount) == (
        "Complaints",
        "person",
        1.0,
        None,
    )


def test_a_missing_min_confidence_is_1_0_and_a_set_one_is_kept() -> None:
    d = doc(topics={"A": {"mode": "draft"}, "B": {"mode": "draft", "min_confidence": 0.85}})
    a, b = policy_to_topics(d)
    assert (a.min_confidence, b.min_confidence) == (1.0, 0.85)


def test_an_empty_policy_gives_an_empty_list() -> None:
    assert policy_to_topics(doc()) == []
