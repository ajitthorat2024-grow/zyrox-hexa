"""M5.1: the policy file loader (ADR-0025 points 2, 3, 4 and 6). No database."""

from decimal import Decimal
from pathlib import Path

import pytest

from zyrox.policy.loader import PolicyDoc, load_policy

DEFAULT_FILE = Path(__file__).resolve().parents[2] / "policies" / "default.yaml"


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "policy.yaml"
    path.write_text(body, encoding="utf-8")
    return path


GOOD = """\
version: 1
currency: INR
sensitive_topics: [Complaints]
topics:
  Refunds: {mode: draft, min_confidence: 0.85, max_amount: 25000}
  Orders: {mode: draft, min_confidence: 0.85}
"""


def test_the_default_policy_file_exists_and_loads() -> None:
    assert DEFAULT_FILE.is_file()
    doc = load_policy(DEFAULT_FILE)
    assert isinstance(doc, PolicyDoc)
    assert doc.version == 1


def test_the_default_policy_uses_the_demo_values_ajit_set() -> None:
    doc = load_policy(DEFAULT_FILE)
    assert doc.currency == "INR"
    assert doc.topics["Refunds"].max_amount == Decimal("25000")
    assert doc.topics["Refunds"].min_confidence == pytest.approx(0.85)
    assert doc.topics["Orders"].min_confidence == pytest.approx(0.85)


def test_the_refund_limit_is_a_decimal_never_a_float() -> None:
    doc = load_policy(DEFAULT_FILE)
    limit = doc.topics["Refunds"].max_amount
    assert isinstance(limit, Decimal)


def test_orders_have_no_amount_limit() -> None:
    assert load_policy(DEFAULT_FILE).topics["Orders"].max_amount is None


def test_complaints_are_a_sensitive_topic_in_the_default_policy() -> None:
    assert "Complaints" in load_policy(DEFAULT_FILE).sensitive_topics


def test_the_default_policy_only_uses_draft_or_person() -> None:
    for rule in load_policy(DEFAULT_FILE).topics.values():
        assert rule.mode in {"draft", "person"}


def test_a_good_file_loads_from_any_path(tmp_path: Path) -> None:
    doc = load_policy(write(tmp_path, GOOD))
    assert doc.topics["Refunds"].mode == "draft"
    assert doc.topics["Refunds"].max_amount == Decimal("25000")


@pytest.mark.parametrize("mode", ["draft", "person"])
def test_the_two_allowed_modes_load(tmp_path: Path, mode: str) -> None:
    body = GOOD.replace("Orders: {mode: draft", f"Orders: {{mode: {mode}")
    assert load_policy(write(tmp_path, body)).topics["Orders"].mode == mode


def test_auto_send_is_refused_when_the_file_is_loaded(tmp_path: Path) -> None:
    body = GOOD.replace("Refunds: {mode: draft", "Refunds: {mode: auto_send")
    with pytest.raises(ValueError):
        load_policy(write(tmp_path, body))


@pytest.mark.parametrize("mode", ["send", "AUTO_SEND", "", "approve"])
def test_any_other_mode_is_refused(tmp_path: Path, mode: str) -> None:
    body = GOOD.replace("Orders: {mode: draft", f"Orders: {{mode: '{mode}'")
    with pytest.raises(ValueError):
        load_policy(write(tmp_path, body))


def test_a_rule_with_no_mode_does_not_load(tmp_path: Path) -> None:
    body = GOOD.replace(
        "Orders: {mode: draft, min_confidence: 0.85}", "Orders: {min_confidence: 0.85}"
    )
    with pytest.raises(ValueError):
        load_policy(write(tmp_path, body))


def test_a_missing_min_confidence_loads_as_none_so_the_engine_fails_closed(tmp_path: Path) -> None:
    body = GOOD.replace("Orders: {mode: draft, min_confidence: 0.85}", "Orders: {mode: draft}")
    doc = load_policy(write(tmp_path, body))
    assert doc.topics["Orders"].min_confidence is None


def test_a_missing_max_amount_loads_as_none(tmp_path: Path) -> None:
    body = GOOD.replace(", max_amount: 25000", "")
    doc = load_policy(write(tmp_path, body))
    assert doc.topics["Refunds"].max_amount is None


def test_an_amount_written_with_decimals_keeps_its_exact_value(tmp_path: Path) -> None:
    body = GOOD.replace("max_amount: 25000", "max_amount: '25000.50'")
    doc = load_policy(write(tmp_path, body))
    assert doc.topics["Refunds"].max_amount == Decimal("25000.50")


def test_a_file_that_is_not_yaml_does_not_load(tmp_path: Path) -> None:
    with pytest.raises(Exception):  # noqa: B017
        load_policy(write(tmp_path, "topics: [unclosed"))
