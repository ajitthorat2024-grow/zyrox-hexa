# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""M5.2c: the `compose` job on the real database (ADR-0025, ADR-0026). Nothing is ever sent.

Interface assumed: see `compose_helpers.py`. Decisions come from the plan: person items store a
reason code and fixed text only; a draft stores the wording with `{{slot}}` tokens; a customer
system that cannot be reached defers the job 5 minutes and writes nothing.
"""

import json
import logging
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from sqlalchemy import Engine

from tests.integration.compose_helpers import (
    ORDER_A,
    ORDER_B,
    REFUND_ID,
    SENTINEL_AMOUNT,
    SENTINEL_EMAIL,
    SENTINEL_NAME,
    World,
    add_mail,
    compose_jobs,
    decided,
    drafts,
    enqueue_compose,
    handler_for,
    make_world,  # noqa: F401  (fixture)
    outbox_count,
    review_items,
    run_compose,
    sentinel_system,
    world,  # noqa: F401  (fixture)
)
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from zyrox.common.db import tenant_session
from zyrox.queue import Job, PermanentError
from zyrox.queue.jobs import DeferredError

FORBIDDEN = [
    "Zorblat",
    "Quimby",
    SENTINEL_AMOUNT,
    "4,321",
    SENTINEL_EMAIL,
    "mail-7.example",
    "98765 41001",
]


def blob(rows: list[Any]) -> str:
    return " ".join(json.dumps([str(v) for v in tuple(r)]) for r in rows)


# ---- 10. a draft: one review item, one draft, one audit row ------------------------------------


def test_an_approved_refund_with_a_future_date_saves_a_pending_item_a_draft_and_an_audit_row(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world)
    assert run_compose(app_engine, owner_engine, world, message, sentinel_system()) == "done"
    (item,) = review_items(owner_engine, world.tenant)
    (draft,) = drafts(owner_engine, world.tenant)
    (event,) = decided(owner_engine, world.tenant)
    assert (item.status, item.inbound_message_id) == ("pending", message)
    assert draft.review_item_id == item.id
    assert (draft.template_id, draft.template_version, draft.policy_version) == (
        "refund_approved",
        1,
        1,
    )
    assert draft.model is None
    assert draft.prompt_version is None
    assert "{{refund_amount}}" in draft.body_template
    assert event.subject_id == str(message)
    assert event.detail["mode"] == "draft"
    assert event.detail["template_id"] == "refund_approved"
    assert event.detail["template_version"] == 1
    assert event.detail["policy_version"] == 1
    assert event.detail["intent"] == "REFUND_STATUS"


def test_the_audit_row_and_the_review_item_carry_the_trace_id_of_the_message(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world)
    run_compose(app_engine, owner_engine, world, message, sentinel_system())
    (item,) = review_items(owner_engine, world.tenant)
    (event,) = decided(owner_engine, world.tenant)
    assert item.trace_id.startswith("trace-")
    assert event.trace_id == item.trace_id


def test_the_draft_checks_are_recorded_and_all_passed(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world)
    run_compose(app_engine, owner_engine, world, message, sentinel_system())
    (draft,) = drafts(owner_engine, world.tenant)
    assert draft.checks
    assert all(c["passed"] is True for c in draft.checks)
    (event,) = decided(owner_engine, world.tenant)
    assert event.detail["checks"]  # names and pass flags only
    assert all(c["passed"] is True for c in event.detail["checks"])


def test_the_facts_are_references_to_record_ids_not_values(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world)
    run_compose(app_engine, owner_engine, world, message, sentinel_system())
    (draft,) = drafts(owner_engine, world.tenant)
    assert {f["slot"] for f in draft.facts} >= {"refund_id", "refund_amount"}
    assert all(
        set(f) == {"label", "slot", "source_table", "source_ref", "field"} for f in draft.facts
    )
    assert any(f["source_ref"] == REFUND_ID for f in draft.facts)


def test_an_order_status_mail_with_one_order_saves_a_delivery_draft(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world, topic="Orders", intent="ORDER_STATUS")
    run_compose(app_engine, owner_engine, world, message, sentinel_system())
    (draft,) = drafts(owner_engine, world.tenant)
    assert draft.template_id == "delivery_status"
    assert "{{order_status}}" in draft.body_template


# ---- the order id named in the mail ------------------------------------------------------------


TWO_ORDERS = {ORDER_A: "shipped", ORDER_B: "placed"}


def order_entities(*ids: str) -> list[dict[str, str]]:
    return [{"type": "order_id", "value": i} for i in ids]


def test_the_one_order_id_named_in_the_mail_is_the_one_used(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(
        owner_engine,
        world,
        topic="Orders",
        intent="ORDER_STATUS",
        entities=order_entities(ORDER_B),
    )
    run_compose(app_engine, owner_engine, world, message, sentinel_system(orders=TWO_ORDERS))
    (draft,) = drafts(owner_engine, world.tenant)
    refs = {f["source_ref"] for f in draft.facts}
    assert ORDER_B in refs
    assert ORDER_A not in refs


def test_the_same_order_id_twice_in_the_mail_counts_as_one(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(
        owner_engine,
        world,
        topic="Orders",
        intent="ORDER_STATUS",
        entities=order_entities(ORDER_B, ORDER_B),
    )
    run_compose(app_engine, owner_engine, world, message, sentinel_system(orders=TWO_ORDERS))
    assert len(drafts(owner_engine, world.tenant)) == 1


def test_two_different_order_ids_in_the_mail_go_to_a_person_as_ambiguous(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(
        owner_engine,
        world,
        topic="Orders",
        intent="ORDER_STATUS",
        entities=order_entities(ORDER_A, ORDER_B),
    )
    run_compose(app_engine, owner_engine, world, message, sentinel_system(orders=TWO_ORDERS))
    (item,) = review_items(owner_engine, world.tenant)
    assert item.reason_code == "order_ambiguous"
    assert drafts(owner_engine, world.tenant) == []


def test_an_amount_entity_in_the_mail_is_not_taken_for_an_order_id(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(
        owner_engine,
        world,
        topic="Orders",
        intent="ORDER_STATUS",
        entities=[{"type": "amount", "value": "500"}],
    )
    run_compose(app_engine, owner_engine, world, message, sentinel_system())
    assert len(drafts(owner_engine, world.tenant)) == 1


# ---- 11. running again writes nothing more -----------------------------------------------------


def test_running_the_job_twice_leaves_one_item_one_draft_and_one_audit_row(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world)
    system = sentinel_system()
    run_compose(app_engine, owner_engine, world, message, system)
    assert run_compose(app_engine, owner_engine, world, message, system) == "done"
    assert len(review_items(owner_engine, world.tenant)) == 1
    assert len(drafts(owner_engine, world.tenant)) == 1
    assert len(decided(owner_engine, world.tenant)) == 1


def test_running_a_person_case_twice_leaves_one_item_and_one_audit_row(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world, confidence=0.5)
    system = sentinel_system()
    run_compose(app_engine, owner_engine, world, message, system)
    run_compose(app_engine, owner_engine, world, message, system)
    assert len(review_items(owner_engine, world.tenant)) == 1
    assert len(decided(owner_engine, world.tenant)) == 1


def test_queueing_the_job_twice_for_one_message_leaves_one_job(
    owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world)
    enqueue_compose(owner_engine, world.tenant, message)
    enqueue_compose(owner_engine, world.tenant, message)
    assert len(compose_jobs(owner_engine, world.tenant)) == 1


# ---- 12. the customer system is down -----------------------------------------------------------


def a_job(world: World, message: Any) -> Job:
    return Job(1, world.tenant, "compose", {"message_id": str(message)}, 1, 5)


def test_a_customer_system_that_is_down_defers_the_job_five_minutes_and_writes_nothing(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world)
    system = sentinel_system()
    system.error = psycopg.OperationalError("connection refused to host db.internal")
    handler = handler_for(app_engine, system)
    with pytest.raises(DeferredError) as raised, tenant_session(app_engine, world.tenant) as s:
        handler(s, a_job(world, message))
    assert raised.value.delay == timedelta(minutes=5)
    assert review_items(owner_engine, world.tenant) == []
    assert drafts(owner_engine, world.tenant) == []
    assert decided(owner_engine, world.tenant) == []


def test_a_down_customer_system_leaves_the_job_pending_through_the_queue(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world)
    system = sentinel_system()
    system.error = TimeoutError("statement timeout")
    for _ in range(4):
        assert run_compose(app_engine, owner_engine, world, message, system) == "pending"
    assert [j.status for j in compose_jobs(owner_engine, world.tenant)] == ["pending"]
    assert review_items(owner_engine, world.tenant) == []


def test_after_the_customer_system_recovers_the_same_job_succeeds_with_one_live_call(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world)
    system = sentinel_system()
    system.error = psycopg.OperationalError("connection refused")
    run_compose(app_engine, owner_engine, world, message, system)
    system.error = None
    before = system.lookups("email")
    assert run_compose(app_engine, owner_engine, world, message, system) == "done"
    assert system.lookups("email") == before + 1  # asked live, once; nothing cached
    assert len(drafts(owner_engine, world.tenant)) == 1


def test_old_data_is_never_used_when_the_customer_system_goes_down_for_the_next_mail(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    first = add_mail(owner_engine, world)
    second = add_mail(owner_engine, world)
    system = sentinel_system()
    assert run_compose(app_engine, owner_engine, world, first, system) == "done"
    system.error = psycopg.OperationalError("connection refused")
    assert run_compose(app_engine, owner_engine, world, second, system) == "pending"
    assert [r.inbound_message_id for r in review_items(owner_engine, world.tenant)] == [first]


# ---- 13. every way to a person -----------------------------------------------------------------


PERSON_CASES = [
    # id, mail arguments, system arguments, code, asks the customer system?
    ("low_confidence", {"confidence": 0.84}, {}, "low_confidence", False),
    ("sensitive", {"topic": "Complaints"}, {}, "sensitive_topic", False),
    ("needs_person", {"needs_person": True}, {}, "needs_person", False),
    ("unverified", {"link": ("order_id", "C91001", False)}, {}, "not_verified", False),
    ("no_match", {"link": ("none", None, False)}, {}, "no_match", False),
    ("no_link_row", {"link": None}, {}, "no_match", False),
    (
        "delivery_issue",
        {"topic": "Delivery", "intent": "DELIVERY_ISSUE"},
        {},
        "delivery_issue",
        False,
    ),
    ("over_limit", {}, {"amount": "25000.01"}, "amount_over_limit", True),
    ("rejected", {}, {"refund_status": "rejected"}, "refund_rejected", True),
    ("overdue", {}, {"in_days": -2}, "refund_overdue", True),
    ("no_refund", {}, {"refund_status": None}, "no_refund_found", True),
    ("other_currency", {}, {"currency": "USD"}, "currency_mismatch", True),
]


@pytest.mark.parametrize(
    ("mail", "system_args", "code", "asks"),
    [c[1:] for c in PERSON_CASES],
    ids=[c[0] for c in PERSON_CASES],
)
def test_each_person_case_saves_one_item_with_its_reason_and_no_draft(
    app_engine: Engine,
    owner_engine: Engine,
    world: World,
    mail: dict[str, Any],
    system_args: dict[str, Any],
    code: str,
    asks: bool,
) -> None:
    message = add_mail(owner_engine, world, **mail)
    system = sentinel_system(**system_args)
    assert run_compose(app_engine, owner_engine, world, message, system) == "done"
    (item,) = review_items(owner_engine, world.tenant)
    assert (item.status, item.reason_code) == ("pending", code)
    assert item.reason_text
    assert drafts(owner_engine, world.tenant) == []
    (event,) = decided(owner_engine, world.tenant)
    assert (event.detail["mode"], event.detail["reason_code"]) == ("person", code)
    assert (len(system.calls) > 0) is asks


def test_a_delivery_problem_never_asks_the_customer_system_even_to_open_it(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world, topic="Delivery", intent="DELIVERY_ISSUE")
    opened: list[Any] = []
    run_compose(app_engine, owner_engine, world, message, sentinel_system(), opened)
    assert opened == []


@pytest.mark.parametrize(
    "mail",
    [{"confidence": 0.84}, {"topic": "Complaints"}, {"needs_person": True}, {"link": None}],
)
def test_a_stopped_mail_does_not_open_the_customer_system(
    app_engine: Engine, owner_engine: Engine, world: World, mail: dict[str, Any]
) -> None:
    message = add_mail(owner_engine, world, **mail)
    opened: list[Any] = []
    run_compose(app_engine, owner_engine, world, message, sentinel_system(), opened)
    assert opened == []
    assert len(review_items(owner_engine, world.tenant)) == 1


def test_an_intent_outside_the_three_writes_nothing(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world, intent="GENERAL_QUESTION", topic="Other")
    system = sentinel_system()
    assert run_compose(app_engine, owner_engine, world, message, system) == "done"
    assert review_items(owner_engine, world.tenant) == []
    assert decided(owner_engine, world.tenant) == []
    assert system.calls == []


def test_a_message_without_a_classification_writes_nothing(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world, classify=False)
    assert run_compose(app_engine, owner_engine, world, message, sentinel_system()) == "done"
    assert review_items(owner_engine, world.tenant) == []
    assert decided(owner_engine, world.tenant) == []


def test_a_message_that_is_gone_is_a_permanent_failure(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    from uuid import uuid4

    handler = handler_for(app_engine, sentinel_system())
    with pytest.raises(PermanentError), tenant_session(app_engine, world.tenant) as s:
        handler(s, a_job(world, uuid4()))
    assert review_items(owner_engine, world.tenant) == []


# ---- 14. the record is gone --------------------------------------------------------------------


def test_a_linked_record_that_no_longer_exists_goes_to_a_person_as_no_match(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world)
    system = sentinel_system(known=False)
    assert run_compose(app_engine, owner_engine, world, message, system) == "done"
    (item,) = review_items(owner_engine, world.tenant)
    assert item.reason_code == "no_match"
    assert drafts(owner_engine, world.tenant) == []


# ---- 15. nothing is sent -----------------------------------------------------------------------


def test_no_compose_run_adds_an_outbox_row(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    before = outbox_count(owner_engine, world.tenant)
    draft = add_mail(owner_engine, world)
    stopped = add_mail(owner_engine, world, confidence=0.4)
    rejected = add_mail(owner_engine, world)
    run_compose(app_engine, owner_engine, world, draft, sentinel_system())
    run_compose(app_engine, owner_engine, world, stopped, sentinel_system())
    run_compose(
        app_engine, owner_engine, world, rejected, sentinel_system(refund_status="rejected")
    )
    assert len(review_items(owner_engine, world.tenant)) == 3
    assert outbox_count(owner_engine, world.tenant) == before


def test_no_compose_run_queues_a_send_or_any_other_job(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world)
    run_compose(app_engine, owner_engine, world, message, sentinel_system())
    from tests.integration.compose_helpers import rows

    kinds = {
        r.kind
        for r in rows(owner_engine, "select kind from jobs where tenant_id = :t", world.tenant)
    }
    assert kinds == {"compose"}


# ---- 16. no customer value anywhere ------------------------------------------------------------


def test_no_name_amount_or_email_reaches_any_new_row(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    runs: list[tuple[dict[str, Any], dict[str, Any]]] = [
        ({}, {}),
        ({"confidence": 0.5}, {}),
        ({}, {"refund_status": "rejected"}),
        ({}, {"amount": "25000.01"}),
        ({"topic": "Orders", "intent": "ORDER_STATUS"}, {}),
    ]
    for kwargs, system_args in runs:
        message = add_mail(owner_engine, world, **kwargs)
        run_compose(app_engine, owner_engine, world, message, sentinel_system(**system_args))
    assert len(review_items(owner_engine, world.tenant)) == 5
    stored = " ".join(
        [
            blob(review_items(owner_engine, world.tenant)),
            blob(drafts(owner_engine, world.tenant)),
            blob(decided(owner_engine, world.tenant)),
        ]
    )
    for value in FORBIDDEN:
        assert value not in stored


def test_no_name_amount_or_email_reaches_the_logs(
    app_engine: Engine,
    owner_engine: Engine,
    world: World,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    ok = add_mail(owner_engine, world)
    stopped = add_mail(owner_engine, world, confidence=0.4)
    down = add_mail(owner_engine, world)
    run_compose(app_engine, owner_engine, world, ok, sentinel_system())
    run_compose(app_engine, owner_engine, world, stopped, sentinel_system())
    broken = sentinel_system()
    broken.error = psycopg.OperationalError("connection refused to host db.internal")
    run_compose(app_engine, owner_engine, world, down, broken)
    for value in FORBIDDEN:
        assert value not in caplog.text
    assert "db.internal" not in caplog.text


def test_one_log_line_per_decision_names_the_id_mode_and_code_only(
    app_engine: Engine,
    owner_engine: Engine,
    world: World,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    message = add_mail(owner_engine, world, confidence=0.4)
    run_compose(app_engine, owner_engine, world, message, sentinel_system())
    lines = [r.getMessage() for r in caplog.records if "compose_done" in r.getMessage()]
    assert lines == [f"compose_done id={message} mode=person code=low_confidence"]


def test_the_review_item_holds_only_the_fixed_reason_text(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    from zyrox.compose.service import REASON_TEXT

    message = add_mail(owner_engine, world, confidence=0.4)
    run_compose(app_engine, owner_engine, world, message, sentinel_system())
    (item,) = review_items(owner_engine, world.tenant)
    assert item.reason_text == REASON_TEXT["low_confidence"]


def test_the_stored_wording_of_a_draft_has_tokens_and_no_customer_value(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_mail(owner_engine, world)
    run_compose(app_engine, owner_engine, world, message, sentinel_system())
    (draft,) = drafts(owner_engine, world.tenant)
    assert "{{customer_name}}" in draft.body_template
    for value in FORBIDDEN:
        assert value not in draft.body_template
    assert SENTINEL_NAME not in draft.body_template
