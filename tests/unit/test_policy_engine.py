"""M5.1: gate G7, the policy decision (ADR-0025 points 3 and 4). Pure logic, no database."""

import ast
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from zyrox.policy.engine import decide
from zyrox.policy.loader import PolicyDecision, PolicyDoc

POLICY_DIR = Path(__file__).resolve().parents[2] / "src" / "zyrox" / "policy"

DOC = PolicyDoc.model_validate(
    {
        "version": 1,
        "currency": "INR",
        "sensitive_topics": ["Complaints"],
        "topics": {
            "Refunds": {"mode": "draft", "min_confidence": 0.85, "max_amount": "25000"},
            "Orders": {"mode": "draft", "min_confidence": 0.85, "max_amount": None},
            "Billing": {"mode": "person", "min_confidence": 0.5, "max_amount": None},
            "Shipping": {"mode": "draft", "min_confidence": None, "max_amount": None},
            "Returns": {"mode": "draft", "min_confidence": 0.8, "max_amount": None},
        },
    }
)
NO_LIMIT = PolicyDoc.model_validate(
    {
        "version": 1,
        "currency": "INR",
        "sensitive_topics": [],
        "topics": {"Refunds": {"mode": "draft", "min_confidence": 0.85, "max_amount": None}},
    }
)


def ask(doc: PolicyDoc = DOC, version: int = 7, **overrides: Any) -> PolicyDecision:
    args: dict[str, Any] = {
        "topic": "Refunds",
        "intent": "REFUND_STATUS",
        "confidence": 0.95,
        "needs_person": False,
        "amount": Decimal("1200"),
        "currency": "INR",
    }
    args.update(overrides)
    return decide(doc, version, **args)


def test_a_confident_in_limit_refund_status_may_be_drafted() -> None:
    d = ask()
    assert d.mode == "draft"
    assert d.policy_version == 7


def test_the_decision_carries_a_reason_and_the_policy_version() -> None:
    d = ask(version=3, confidence=0.1)
    assert d.policy_version == 3
    assert d.reason_code
    assert d.reason_text


def test_an_order_with_no_amount_may_be_drafted() -> None:
    assert ask(topic="Orders", intent="ORDER_STATUS", amount=None, currency=None).mode == "draft"


def test_confidence_below_the_minimum_goes_to_a_person() -> None:
    d = ask(confidence=0.84)
    assert (d.mode, d.reason_code) == ("person", "low_confidence")


def test_confidence_exactly_at_the_minimum_is_allowed() -> None:
    assert ask(confidence=0.85).mode == "draft"


def test_a_refund_over_the_limit_goes_to_a_person() -> None:
    d = ask(amount=Decimal("42990"))
    assert (d.mode, d.reason_code) == ("person", "amount_over_limit")


def test_one_paisa_over_the_limit_goes_to_a_person() -> None:
    assert ask(amount=Decimal("25000.01")).mode == "person"


def test_an_amount_exactly_at_the_limit_is_allowed() -> None:
    assert ask(amount=Decimal("25000.00")).mode == "draft"


def test_a_different_currency_goes_to_a_person_even_for_a_small_amount() -> None:
    d = ask(amount=Decimal("10"), currency="USD")
    assert (d.mode, d.reason_code) == ("person", "currency_mismatch")


def test_an_amount_with_no_currency_goes_to_a_person() -> None:
    assert ask(amount=Decimal("10"), currency=None).mode == "person"


def test_a_sensitive_topic_goes_to_a_person_however_confident() -> None:
    d = ask(topic="Complaints", intent="COMPLAINT", confidence=1.0, amount=None, currency=None)
    assert (d.mode, d.reason_code) == ("person", "sensitive_topic")


def test_a_message_flagged_needs_person_goes_to_a_person() -> None:
    d = ask(needs_person=True, confidence=1.0)
    assert (d.mode, d.reason_code) == ("person", "needs_person")


def test_a_topic_with_no_rule_goes_to_a_person() -> None:
    d = ask(topic="Gardening", intent="UNKNOWN_THING", amount=None, currency=None)
    assert (d.mode, d.reason_code) == ("person", "no_policy")


def test_an_empty_policy_decides_person_for_everything() -> None:
    empty = PolicyDoc.model_validate(
        {"version": 1, "currency": "INR", "sensitive_topics": [], "topics": {}}
    )
    assert ask(doc=empty).mode == "person"
    assert ask(doc=empty, topic="Orders", amount=None, currency=None).mode == "person"


def test_a_missing_min_confidence_fails_closed_to_a_person() -> None:
    d = ask(topic="Shipping", intent="ORDER_STATUS", confidence=1.0, amount=None, currency=None)
    assert (d.mode, d.reason_code) == ("person", "no_policy")


def test_a_refund_topic_with_no_max_amount_fails_closed_to_a_person() -> None:
    d = ask(doc=NO_LIMIT, amount=Decimal("1"))
    assert (d.mode, d.reason_code) == ("person", "no_policy")


def test_a_topic_whose_rule_says_person_is_never_drafted() -> None:
    d = ask(topic="Billing", intent="BILLING_QUERY", confidence=1.0, amount=None, currency=None)
    assert d.mode == "person"


def test_the_mode_is_only_ever_draft_or_person() -> None:
    cases = [
        ask(),
        ask(confidence=0.0),
        ask(amount=Decimal("99999999")),
        ask(topic="Nothing"),
        ask(needs_person=True),
    ]
    assert {c.mode for c in cases} <= {"draft", "person"}


def test_a_person_decision_never_repeats_the_amount_in_its_reason() -> None:
    d = ask(amount=Decimal("42990"))
    assert "42990" not in d.reason_text
    assert "42,990" not in d.reason_text


def test_the_same_inputs_give_the_same_decision() -> None:
    assert ask(amount=Decimal("42990")) == ask(amount=Decimal("42990"))


def test_the_policy_module_exists_and_never_imports_the_effects_layer() -> None:
    files = sorted(POLICY_DIR.glob("*.py"))
    assert {f.name for f in files} >= {"engine.py", "loader.py", "store.py"}
    banned = ("zyrox.effects", "smtplib", "boto3", "googleapiclient")
    for file in files:
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for name in names:
                assert not name.startswith(banned), f"{file.name} imports {name}"


@pytest.mark.parametrize("confidence", [0.0, 0.5, 0.849])
def test_every_confidence_below_the_minimum_goes_to_a_person(confidence: float) -> None:
    assert ask(confidence=confidence).mode == "person"
