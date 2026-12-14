"""M5.2b-2: the decision tables: draft from the record, or a person (ADR-0026, ADR-0025).

Pure logic, invented values. A `Plan` carries field references, never customer values.
"""

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from zyrox.compose.tables import (
    Action,
    Plan,
    plan_delivery_status,
    plan_for_intent,
    plan_refund_status,
)
from zyrox.customer.context import CustomerContext, OrderView
from zyrox.customer.panel import RefundView

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
FUTURE = NOW + timedelta(days=5)
PAST = NOW - timedelta(days=2)
WORDS = {"placed": "placed", "shipped": "shipped", "delivered": "delivered"}
FIELD_REFERENCE = re.compile(r"^[a-z_]+\.[a-z_]+$")

# Sentinels: if any of these shows up in a Plan, a customer value leaked into it.
SENTINEL_NAME = "Zorblat Quimby"
SENTINEL_REFUND = "RF-777777"
SENTINEL_ORDER = "ZR-2026-777777"
SENTINEL_AMOUNT = "98765.43"


def a_refund(status: str = "approved", expected_by: datetime | None = FUTURE) -> RefundView:
    return RefundView(
        refund_id="RF-000123",
        amount=Decimal("2450.00"),
        currency="INR",
        status=status,
        expected_by=expected_by,
    )


def an_order(order_id: str = "ZR-2026-001005", status: str = "shipped") -> OrderView:
    return OrderView(order_id=order_id, status=status, total=Decimal("2450.00"), currency="INR")


def ctx(refund: RefundView | None = None, orders: list[OrderView] | None = None) -> CustomerContext:
    return CustomerContext(name="Asha Rao", refund=refund, orders=orders or [])


def escalated(plan: Plan, code: str) -> None:
    assert plan.action is Action.ESCALATE
    assert plan.reason_code == code
    assert plan.template is None


# ---- refund table ------------------------------------------------------------------------


def test_an_approved_refund_with_a_future_date_gets_the_approved_draft() -> None:
    plan = plan_refund_status(ctx(a_refund("approved", FUTURE)), NOW)
    assert plan.action is Action.ANSWER
    assert plan.template == "refund_approved"
    assert plan.reason_code is None


def test_an_approved_refund_with_a_past_date_goes_to_a_person() -> None:
    escalated(plan_refund_status(ctx(a_refund("approved", PAST)), NOW), "refund_overdue")


def test_an_approved_refund_with_no_date_goes_to_a_person() -> None:
    escalated(plan_refund_status(ctx(a_refund("approved", None)), NOW), "refund_overdue")


def test_a_date_equal_to_now_is_not_in_the_future() -> None:
    escalated(plan_refund_status(ctx(a_refund("approved", NOW)), NOW), "refund_overdue")


def test_a_date_without_a_time_zone_is_read_as_utc() -> None:
    naive_future = (NOW + timedelta(days=1)).replace(tzinfo=None)
    naive_past = (NOW - timedelta(days=1)).replace(tzinfo=None)
    assert plan_refund_status(ctx(a_refund("approved", naive_future)), NOW).action is Action.ANSWER
    escalated(plan_refund_status(ctx(a_refund("approved", naive_past)), NOW), "refund_overdue")


def test_a_future_date_in_another_zone_is_compared_as_the_same_moment() -> None:
    from datetime import timezone

    ist = timezone(timedelta(hours=5, minutes=30))
    just_past = (NOW - timedelta(minutes=1)).astimezone(ist)
    escalated(plan_refund_status(ctx(a_refund("approved", just_past)), NOW), "refund_overdue")


@pytest.mark.parametrize("expected_by", [None, PAST, FUTURE])
def test_a_processing_refund_gets_the_processing_draft_whatever_the_date(
    expected_by: datetime | None,
) -> None:
    plan = plan_refund_status(ctx(a_refund("processing", expected_by)), NOW)
    assert (plan.action, plan.template) == (Action.ANSWER, "refund_processing")


def test_a_rejected_refund_goes_to_a_person() -> None:
    escalated(plan_refund_status(ctx(a_refund("rejected")), NOW), "refund_rejected")


@pytest.mark.parametrize("status", ["requested", "paid", "REFUNDED", "", "on hold"])
def test_any_other_refund_status_goes_to_a_person_as_unknown(status: str) -> None:
    escalated(plan_refund_status(ctx(a_refund(status)), NOW), "unknown_status")


def test_no_refund_on_record_goes_to_a_person() -> None:
    escalated(plan_refund_status(ctx(None), NOW), "no_refund_found")


@pytest.mark.parametrize("status", [" Approved ", "APPROVED", "approved\n"])
def test_the_status_is_trimmed_and_read_without_regard_to_case(status: str) -> None:
    plan = plan_refund_status(ctx(a_refund(status, FUTURE)), NOW)
    assert (plan.action, plan.template) == (Action.ANSWER, "refund_approved")


def test_a_processing_status_is_matched_case_insensitively() -> None:
    plan = plan_refund_status(ctx(a_refund(" Processing ")), NOW)
    assert plan.template == "refund_processing"


def test_a_refund_answer_names_its_slots_as_field_references() -> None:
    plan = plan_refund_status(ctx(a_refund("approved", FUTURE)), NOW)
    assert set(plan.slots) == {"customer_name", "refund_id", "refund_amount"}
    assert plan.slots["refund_id"] == "refunds.refund_id"
    assert all(FIELD_REFERENCE.match(v) for v in plan.slots.values())


# ---- delivery table ----------------------------------------------------------------------


@pytest.mark.parametrize("status", ["placed", "shipped", "delivered"])
def test_a_known_order_status_gets_the_delivery_draft_with_the_approved_word(status: str) -> None:
    plan = plan_delivery_status(ctx(orders=[an_order(status=status)]), "ZR-2026-001005", WORDS)
    assert (plan.action, plan.template) == (Action.ANSWER, "delivery_status")
    assert plan.slots["order_status"] == status
    assert plan.order_id == "ZR-2026-001005"


def test_the_status_is_trimmed_and_lowercased_before_the_word_list() -> None:
    plan = plan_delivery_status(ctx(orders=[an_order(status=" Shipped ")]), None, WORDS)
    assert plan.slots["order_status"] == "shipped"


@pytest.mark.parametrize("status", ["cancelled", "out for delivery", "", "Returned"])
def test_a_status_not_on_the_list_goes_to_a_person(status: str) -> None:
    plan = plan_delivery_status(ctx(orders=[an_order(status=status)]), "ZR-2026-001005", WORDS)
    escalated(plan, "unknown_status")


def test_an_order_id_that_is_not_the_customers_goes_to_a_person() -> None:
    plan = plan_delivery_status(ctx(orders=[an_order()]), "ZR-2026-999999", WORDS)
    escalated(plan, "order_ambiguous")


def test_with_no_order_id_and_one_order_that_order_is_used() -> None:
    plan = plan_delivery_status(ctx(orders=[an_order("ZR-2026-001005")]), None, WORDS)
    assert plan.action is Action.ANSWER
    assert plan.order_id == "ZR-2026-001005"


def test_with_no_order_id_and_several_orders_a_person_decides() -> None:
    orders = [an_order("ZR-2026-001005"), an_order("ZR-2026-001006")]
    escalated(plan_delivery_status(ctx(orders=orders), None, WORDS), "order_ambiguous")


def test_with_no_order_id_and_no_orders_a_person_decides() -> None:
    escalated(plan_delivery_status(ctx(orders=[]), None, WORDS), "no_order_found")


def test_an_order_id_given_but_no_orders_at_all_is_not_the_customers() -> None:
    plan = plan_delivery_status(ctx(orders=[]), "ZR-2026-001005", WORDS)
    assert plan.action is Action.ESCALATE
    assert plan.reason_code in {"order_ambiguous", "no_order_found"}


def test_the_order_id_match_ignores_case_and_keeps_the_records_spelling() -> None:
    plan = plan_delivery_status(ctx(orders=[an_order("ZR-2026-001005")]), "zr-2026-001005", WORDS)
    assert plan.action is Action.ANSWER
    assert plan.order_id == "ZR-2026-001005"


def test_the_order_chosen_among_several_is_the_one_in_the_mail() -> None:
    orders = [
        an_order("ZR-2026-001005", "delivered"),
        an_order("ZR-2026-001006", "placed"),
    ]
    plan = plan_delivery_status(ctx(orders=orders), "ZR-2026-001006", WORDS)
    assert plan.order_id == "ZR-2026-001006"
    assert plan.slots["order_status"] == "placed"


def test_a_delivery_answer_names_its_record_slots_as_field_references() -> None:
    plan = plan_delivery_status(ctx(orders=[an_order()]), None, WORDS)
    assert set(plan.slots) == {"customer_name", "order_id", "order_status"}
    assert plan.slots["order_id"] == "orders.order_id"
    assert FIELD_REFERENCE.match(plan.slots["customer_name"])
    assert FIELD_REFERENCE.match(plan.slots["order_id"])


def test_a_status_word_list_without_the_word_sends_it_to_a_person() -> None:
    plan = plan_delivery_status(
        ctx(orders=[an_order(status="shipped")]), None, {"placed": "placed"}
    )
    escalated(plan, "unknown_status")


# ---- by intent ---------------------------------------------------------------------------


def run(intent: str, c: CustomerContext, order_id: str | None = None) -> Plan | None:
    return plan_for_intent(intent, c, now=NOW, order_id=order_id, status_words=WORDS)


def test_refund_status_intent_uses_the_refund_table() -> None:
    plan = run("REFUND_STATUS", ctx(a_refund("approved", FUTURE)))
    assert plan is not None and plan.template == "refund_approved"


def test_order_status_intent_uses_the_delivery_table() -> None:
    plan = run("ORDER_STATUS", ctx(orders=[an_order()]))
    assert plan is not None and plan.template == "delivery_status"


def test_a_delivery_issue_always_goes_to_a_person() -> None:
    plan = run("DELIVERY_ISSUE", ctx(orders=[an_order()]))
    assert plan is not None
    escalated(plan, "delivery_issue")


@pytest.mark.parametrize("intent", ["REFUND_REQUEST", "COMPLAINT", "SOMETHING_NEW", ""])
def test_other_intents_make_no_review_item(intent: str) -> None:
    assert run(intent, ctx(a_refund(), [an_order()])) is None


# ---- a plan holds no customer value ------------------------------------------------------


def sentinel_context() -> CustomerContext:
    refund = RefundView(
        refund_id=SENTINEL_REFUND,
        amount=Decimal(SENTINEL_AMOUNT),
        currency="INR",
        status="approved",
        expected_by=FUTURE,
    )
    order = OrderView(
        order_id=SENTINEL_ORDER, status="shipped", total=Decimal(SENTINEL_AMOUNT), currency="INR"
    )
    return CustomerContext(name=SENTINEL_NAME, refund=refund, orders=[order])


@pytest.mark.parametrize(
    "make",
    [
        lambda c: plan_refund_status(c, NOW),
        lambda c: plan_delivery_status(c, SENTINEL_ORDER, WORDS),
        lambda c: plan_delivery_status(c, None, WORDS),
    ],
)
def test_no_plan_carries_a_name_an_amount_or_an_id_from_the_record(make) -> None:  # type: ignore[no-untyped-def]
    plan = make(sentinel_context())
    dumped = plan.model_dump_json()
    for value in (SENTINEL_NAME, "Zorblat", "Quimby", SENTINEL_REFUND, SENTINEL_AMOUNT, "98765"):
        assert value not in dumped
    # the one place an id may appear is the order chosen, which is for the grounding check
    assert SENTINEL_ORDER not in dumped.replace(f'"order_id":"{SENTINEL_ORDER}"', "")


def test_an_escalation_carries_no_customer_value() -> None:
    c = sentinel_context().model_copy(update={"refund": None})
    dumped = plan_refund_status(c, NOW).model_dump_json()
    assert SENTINEL_NAME not in dumped and SENTINEL_ORDER not in dumped


def test_a_plan_is_frozen() -> None:
    plan = plan_refund_status(ctx(a_refund("approved", FUTURE)), NOW)
    with pytest.raises(ValueError, match=r"(?s).+"):
        plan.template = "other"  # type: ignore[misc]


def test_the_two_actions_are_answer_and_escalate() -> None:
    assert {a.value for a in Action} == {"answer", "escalate"}
