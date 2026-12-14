"""M5.2c: the pure compose core, `zyrox.compose.service` (ADR-0026, ADR-0025). No database.

Interface assumed (from `.claude/reports/m5-2c-plan.md`; the coder must match, or tell QA):
- `Inputs(intent, topic, confidence, needs_person, linked, verified, order_ids)`.
- `precheck(doc, version, inp) -> Outcome | None` (None = go on and ask the customer system).
- `build_outcome(doc, version, inp, ctx, *, now, templates_dir=REPLIES_DIR) -> Outcome`; it calls
  the module-level `resolve_slots(plan, ctx)` so a test can plant an invented value.
- `Outcome(mode, reason_code, reason_text, policy_version, template_id, template_version,
  body_template, facts, checks, unmatched_kinds)`.
Invented people and numbers only.
"""

import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from zyrox.compose import service
from zyrox.compose.service import Inputs, Outcome, build_outcome, precheck, resolve_slots
from zyrox.compose.tables import plan_refund_status
from zyrox.compose.templates import REPLIES_DIR, load_template, render
from zyrox.customer.context import CustomerContext, OrderView
from zyrox.customer.panel import RefundView
from zyrox.policy.loader import PolicyDoc, load_policy
from zyrox.policy.store import DEFAULT_FILE

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
VERSION = 1
SENTINEL_NAME = "Zorblat Quimby"
SENTINEL_AMOUNT = "4321.09"
DOC: PolicyDoc = load_policy(DEFAULT_FILE)


def inputs(**over: Any) -> Inputs:
    base: dict[str, Any] = {
        "intent": "REFUND_STATUS",
        "topic": "Refunds",
        "confidence": 0.9,
        "needs_person": False,
        "linked": True,
        "verified": True,
        "order_ids": [],
    }
    return Inputs(**{**base, **over})


def a_refund(
    status: str = "approved",
    amount: str = "2450.00",
    currency: str = "INR",
    days: int | None = 5,
) -> RefundView:
    return RefundView(
        refund_id="RF-000123",
        amount=Decimal(amount),
        currency=currency,
        status=status,
        expected_by=None if days is None else NOW + timedelta(days=days),
    )


def an_order(order_id: str = "ZR-2026-001005", status: str = "shipped") -> OrderView:
    return OrderView(order_id=order_id, status=status, total=Decimal("100.00"), currency="INR")


def ctx(
    refund: RefundView | None = None,
    orders: list[OrderView] | None = None,
    name: str = "Asha Rao",
) -> CustomerContext:
    return CustomerContext(name=name, refund=refund, orders=orders or [])


def decide(inp: Inputs, context: CustomerContext, templates_dir: Path = REPLIES_DIR) -> Outcome:
    """What the handler does: the cheap check first, then the lookup-based one."""
    early = precheck(DOC, VERSION, inp)
    if early is not None:
        return early
    return build_outcome(DOC, VERSION, inp, context, now=NOW, templates_dir=templates_dir)


def person(outcome: Outcome, code: str) -> None:
    assert outcome.mode == "person"
    assert outcome.reason_code == code
    assert outcome.body_template is None
    assert outcome.policy_version == VERSION


# ---- 1. the happy path ---------------------------------------------------------------------


def test_an_approved_refund_with_a_future_date_becomes_a_draft_that_passes_every_check() -> None:
    out = decide(inputs(), ctx(a_refund()))
    assert out.mode == "draft"
    assert (out.template_id, out.template_version) == ("refund_approved", 1)
    assert out.policy_version == VERSION
    assert out.checks and all(c["passed"] is True for c in out.checks)
    assert out.unmatched_kinds == []
    assert out.body_template is not None
    assert "{{refund_amount}}" in out.body_template


def test_the_filled_draft_states_exactly_the_amount_refund_id_and_name_of_the_record() -> None:
    context = ctx(a_refund())
    plan = plan_refund_status(context, NOW)
    text = render(load_template("refund_approved"), resolve_slots(plan, context))
    assert "Hello Asha Rao," in text
    assert "RF-000123" in text
    assert "₹2,450.00" in text


def test_a_refund_in_processing_becomes_a_draft_with_the_processing_template() -> None:
    out = decide(inputs(), ctx(a_refund(status="processing", days=None)))
    assert out.mode == "draft"
    assert out.template_id == "refund_processing"


def test_amounts_in_another_currency_are_shown_with_the_code_and_two_places() -> None:
    context = ctx(a_refund(amount="12", currency="USD"))
    plan = plan_refund_status(context, NOW)
    slots = resolve_slots(plan, context)
    assert slots["refund_amount"] == "USD 12.00"


# ---- 2. policy codes -----------------------------------------------------------------------


def test_confidence_just_under_the_minimum_goes_to_a_person_before_any_lookup() -> None:
    out = precheck(DOC, VERSION, inputs(confidence=0.84))
    assert out is not None
    person(out, "low_confidence")


def test_confidence_at_the_minimum_is_not_stopped_by_the_precheck() -> None:
    assert precheck(DOC, VERSION, inputs(confidence=0.85)) is None


def test_a_sensitive_topic_goes_to_a_person_before_any_lookup() -> None:
    out = precheck(DOC, VERSION, inputs(topic="Complaints"))
    assert out is not None
    person(out, "sensitive_topic")


def test_a_message_flagged_for_a_person_goes_to_a_person_before_any_lookup() -> None:
    out = precheck(DOC, VERSION, inputs(needs_person=True))
    assert out is not None
    person(out, "needs_person")


def test_a_topic_with_no_rule_goes_to_a_person_before_any_lookup() -> None:
    out = precheck(DOC, VERSION, inputs(topic="Shipping"))
    assert out is not None
    person(out, "no_policy")


def test_an_amount_over_the_limit_goes_to_a_person_after_the_lookup() -> None:
    out = decide(inputs(), ctx(a_refund(amount="25000.01")))
    person(out, "amount_over_limit")


def test_an_amount_exactly_at_the_limit_still_gets_a_draft() -> None:
    out = decide(inputs(), ctx(a_refund(amount="25000.00")))
    assert out.mode == "draft"


def test_a_refund_in_another_currency_goes_to_a_person() -> None:
    out = decide(inputs(), ctx(a_refund(currency="USD")))
    person(out, "currency_mismatch")


# ---- 3. link and verification --------------------------------------------------------------


def test_a_mail_with_no_linked_record_is_no_match() -> None:
    out = precheck(DOC, VERSION, inputs(linked=False, verified=False))
    assert out is not None
    person(out, "no_match")


def test_a_linked_but_unverified_match_is_not_verified() -> None:
    out = precheck(DOC, VERSION, inputs(verified=False))
    assert out is not None
    person(out, "not_verified")


def test_a_delivery_problem_always_goes_to_a_person_without_a_lookup() -> None:
    out = precheck(DOC, VERSION, inputs(intent="DELIVERY_ISSUE", topic="Delivery"))
    assert out is not None
    person(out, "delivery_issue")


def test_a_delivery_problem_with_low_confidence_is_still_a_delivery_issue() -> None:
    out = precheck(DOC, VERSION, inputs(intent="DELIVERY_ISSUE", topic="Delivery", confidence=0.2))
    assert out is not None
    person(out, "delivery_issue")


def test_a_delivery_problem_in_a_sensitive_topic_keeps_the_sensitive_code() -> None:
    out = precheck(DOC, VERSION, inputs(intent="DELIVERY_ISSUE", topic="Complaints"))
    assert out is not None
    person(out, "sensitive_topic")


def test_a_flagged_delivery_problem_keeps_the_needs_person_code() -> None:
    out = precheck(
        DOC, VERSION, inputs(intent="DELIVERY_ISSUE", topic="Delivery", needs_person=True)
    )
    assert out is not None
    person(out, "needs_person")


def test_an_unlinked_delivery_problem_is_no_match() -> None:
    out = precheck(
        DOC,
        VERSION,
        inputs(intent="DELIVERY_ISSUE", topic="Delivery", linked=False, verified=False),
    )
    assert out is not None
    person(out, "no_match")


# ---- 4. the decision tables ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("refund", "code"),
    [
        (a_refund(days=-2), "refund_overdue"),
        (a_refund(days=None), "refund_overdue"),
        (a_refund(status="rejected"), "refund_rejected"),
        (a_refund(status="paid"), "unknown_status"),
        (None, "no_refund_found"),
    ],
)
def test_refund_table_escalations_carry_the_tables_reason_code(
    refund: RefundView | None, code: str
) -> None:
    person(decide(inputs(), ctx(refund)), code)


def test_two_orders_and_no_id_in_the_mail_is_ambiguous() -> None:
    orders = [an_order("ZR-2026-001005"), an_order("ZR-2026-001006")]
    out = decide(inputs(intent="ORDER_STATUS", topic="Orders"), ctx(orders=orders))
    person(out, "order_ambiguous")


def test_a_customer_with_no_orders_gets_no_order_found() -> None:
    out = decide(inputs(intent="ORDER_STATUS", topic="Orders"), ctx(orders=[]))
    person(out, "no_order_found")


def test_two_distinct_order_ids_in_the_mail_are_ambiguous_even_if_both_exist() -> None:
    orders = [an_order("ZR-2026-001005"), an_order("ZR-2026-001006")]
    inp = inputs(
        intent="ORDER_STATUS", topic="Orders", order_ids=["ZR-2026-001005", "ZR-2026-001006"]
    )
    person(decide(inp, ctx(orders=orders)), "order_ambiguous")


def test_a_cancelled_order_has_no_approved_status_word() -> None:
    out = decide(
        inputs(intent="ORDER_STATUS", topic="Orders"), ctx(orders=[an_order(status="cancelled")])
    )
    person(out, "unknown_status")


# ---- 5. delivery drafts --------------------------------------------------------------------


@pytest.mark.parametrize("status", ["placed", "shipped", "delivered"])
def test_one_order_in_a_known_status_becomes_a_delivery_draft(status: str) -> None:
    inp = inputs(intent="ORDER_STATUS", topic="Orders")
    out = decide(inp, ctx(orders=[an_order(status=status)]))
    assert out.mode == "draft"
    assert out.template_id == "delivery_status"
    assert all(c["passed"] is True for c in out.checks)


def test_the_delivery_wording_names_the_status_word_and_gives_no_date() -> None:
    from zyrox.compose.tables import plan_delivery_status

    context = ctx(orders=[an_order(status="shipped")])
    template = load_template("delivery_status")
    plan = plan_delivery_status(context, None, template.status_words)
    text = render(template, resolve_slots(plan, context))
    assert "shipped" in text
    assert "ZR-2026-001005" in text
    assert not any(ch.isdigit() for ch in text.replace("ZR-2026-001005", ""))


def test_the_mail_may_name_the_order_when_the_customer_has_several() -> None:
    orders = [an_order("ZR-2026-001005", "shipped"), an_order("ZR-2026-001006", "placed")]
    inp = inputs(intent="ORDER_STATUS", topic="Orders", order_ids=["ZR-2026-001006"])
    out = decide(inp, ctx(orders=orders))
    assert out.mode == "draft"
    assert any(f["source_ref"] == "ZR-2026-001006" for f in out.facts)


def test_an_order_id_that_belongs_to_another_customer_goes_to_a_person() -> None:
    inp = inputs(intent="ORDER_STATUS", topic="Orders", order_ids=["ZR-2026-555555"])
    out = decide(inp, ctx(orders=[an_order()]))
    assert out.mode == "person"
    assert out.body_template is None


# ---- 6. templates --------------------------------------------------------------------------


def copy_replies(tmp_path: Path, change: Callable[[str, dict[str, Any]], None]) -> Path:
    for name in ("refund_approved", "refund_processing", "delivery_status"):
        shutil.copy(REPLIES_DIR / f"{name}.yaml", tmp_path / f"{name}.yaml")
    for path in tmp_path.glob("*.yaml"):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        change(path.stem, raw)
        path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return tmp_path


def test_a_template_without_an_approver_is_not_used(tmp_path: Path) -> None:
    def blank(name: str, raw: dict[str, Any]) -> None:
        raw["approved_by"] = ""

    out = decide(inputs(), ctx(a_refund()), copy_replies(tmp_path, blank))
    person(out, "template_not_approved")


def test_a_template_with_a_digit_in_its_literal_wording_is_invalid(tmp_path: Path) -> None:
    def digit(name: str, raw: dict[str, Any]) -> None:
        raw["body"] = raw["body"].replace("Thank you", "Within 3 days. Thank you")

    out = decide(inputs(), ctx(a_refund()), copy_replies(tmp_path, digit))
    person(out, "template_invalid")


def test_the_unapproved_delivery_template_stops_an_order_status_mail(tmp_path: Path) -> None:
    def blank(name: str, raw: dict[str, Any]) -> None:
        raw["approved_on"] = None

    inp = inputs(intent="ORDER_STATUS", topic="Orders")
    out = decide(inp, ctx(orders=[an_order()]), copy_replies(tmp_path, blank))
    person(out, "template_not_approved")


# ---- 7. planted inventions -----------------------------------------------------------------


def plant(monkeypatch: pytest.MonkeyPatch, slot: str, value: str) -> None:
    real = service.resolve_slots

    def planted(plan: Any, context: CustomerContext) -> dict[str, str]:
        return {**real(plan, context), slot: value}

    monkeypatch.setattr(service, "resolve_slots", planted)


@pytest.mark.parametrize(
    ("slot", "value", "kind"),
    [
        ("refund_amount", "₹9,999.00", "amount"),
        ("refund_id", "RF-999999", "id"),
        ("customer_name", "Mallory Quinn", "name"),
        ("refund_amount", "₹2,450.00 plus 77", "number"),
        ("refund_amount", "₹2,450.00 by 20 Dec 2026", "date"),
    ],
)
def test_an_invented_value_in_a_slot_is_caught_by_the_grounding_check(
    monkeypatch: pytest.MonkeyPatch, slot: str, value: str, kind: str
) -> None:
    plant(monkeypatch, slot, value)
    out = decide(inputs(), ctx(a_refund()))
    person(out, "grounding_failed")
    assert kind in out.unmatched_kinds


def test_an_invented_order_id_in_a_delivery_draft_is_caught(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plant(monkeypatch, "order_id", "ZR-2026-999999")
    out = decide(inputs(intent="ORDER_STATUS", topic="Orders"), ctx(orders=[an_order()]))
    person(out, "grounding_failed")
    assert "id" in out.unmatched_kinds


def test_a_slot_that_cannot_be_resolved_goes_to_a_person_not_a_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(plan: Any, context: CustomerContext) -> dict[str, str]:
        raise KeyError("a slot reference")

    monkeypatch.setattr(service, "resolve_slots", broken)
    person(decide(inputs(), ctx(a_refund())), "template_invalid")


def test_unmatched_kinds_hold_kinds_only_never_the_invented_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plant(monkeypatch, "customer_name", "Mallory Quinn")
    out = decide(inputs(), ctx(a_refund()))
    assert set(out.unmatched_kinds) <= {"amount", "date", "id", "name", "number"}
    assert "Mallory" not in out.model_dump_json()


# ---- 8. no customer value in an Outcome ----------------------------------------------------


def sentinel_context() -> CustomerContext:
    return ctx(a_refund(amount=SENTINEL_AMOUNT), name=SENTINEL_NAME)


def test_a_draft_outcome_holds_no_name_or_amount() -> None:
    out = decide(inputs(), sentinel_context())
    assert out.mode == "draft"
    blob = out.model_dump_json()
    for value in ("Zorblat", "Quimby", SENTINEL_AMOUNT, "4,321"):
        assert value not in blob


def test_facts_hold_ids_and_field_names_only() -> None:
    out = decide(inputs(), sentinel_context())
    assert out.facts
    for fact in out.facts:
        assert set(fact) == {"label", "slot", "source_table", "source_ref", "field"}
        assert "Zorblat" not in json.dumps(fact)
        assert SENTINEL_AMOUNT not in json.dumps(fact)


def test_a_person_outcome_holds_no_name_or_amount_either() -> None:
    out = decide(
        inputs(), ctx(a_refund(status="rejected", amount=SENTINEL_AMOUNT), name=SENTINEL_NAME)
    )
    person(out, "refund_rejected")
    blob = out.model_dump_json()
    for value in ("Zorblat", "Quimby", SENTINEL_AMOUNT):
        assert value not in blob


def test_the_outcome_is_frozen() -> None:
    out = decide(inputs(), ctx(a_refund()))
    with pytest.raises((TypeError, ValueError)):
        out.mode = "person"  # type: ignore[misc]


def test_every_reason_code_has_one_fixed_sentence_without_values() -> None:
    codes = {
        "sensitive_topic",
        "needs_person",
        "no_policy",
        "low_confidence",
        "amount_over_limit",
        "currency_mismatch",
        "no_match",
        "not_verified",
        "delivery_issue",
        "refund_overdue",
        "refund_rejected",
        "unknown_status",
        "no_refund_found",
        "order_ambiguous",
        "no_order_found",
        "template_not_approved",
        "template_invalid",
        "grounding_failed",
    }
    assert codes <= set(service.REASON_TEXT)
    assert all(isinstance(service.REASON_TEXT[c], str) and service.REASON_TEXT[c] for c in codes)
    assert service.COMPOSE_INTENTS == ("REFUND_STATUS", "ORDER_STATUS", "DELIVERY_ISSUE")
