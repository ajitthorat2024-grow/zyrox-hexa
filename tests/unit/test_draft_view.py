"""M5.2d: the pure core of `zyrox.compose.view` (ADR-0026 decision 2). No database.

Interface assumed (from `.claude/reports/m5-2d-plan.md`; the coder must match, or tell QA):
- `fill_draft(body_template, facts, ctx, template) -> tuple[str, list[FactOut]] | None` fills each
  `{{slot}}` live from the record, found by (source_table, field, source_ref) of each stored fact.
  None means a reference is missing (the record changed) and the draft is shown as unavailable.
- A fact out has `label`, `value` and `source` (a model or a dict). `source` reads like
  `refunds RF-000123 · amount`.
Invented people and numbers only.
"""

import ast
import re
from pathlib import Path
from typing import Any

import pytest

from zyrox.compose.templates import REPLIES_DIR, load_template, skeleton
from zyrox.compose.view import fill_draft
from zyrox.customer.context import CustomerContext, OrderView
from zyrox.customer.panel import RefundView
from zyrox.guardrails.grounding import Allowed, grounding_check

ROOT = Path(__file__).resolve().parents[2]
NAME = "Zorblat Quimby"
ORDER = "ZR-2026-000123"
REFUND = "RF-000123"
REF = "C90123"


def refund_facts() -> list[dict[str, str]]:
    return [
        {
            "label": "Customer name",
            "slot": "customer_name",
            "source_table": "customers",
            "source_ref": REF,
            "field": "name",
        },
        {
            "label": "Refund number",
            "slot": "refund_id",
            "source_table": "refunds",
            "source_ref": REFUND,
            "field": "refund_id",
        },
        {
            "label": "Refund amount",
            "slot": "refund_amount",
            "source_table": "refunds",
            "source_ref": REFUND,
            "field": "amount",
        },
    ]


def delivery_facts() -> list[dict[str, str]]:
    return [
        refund_facts()[0],
        {
            "label": "Order number",
            "slot": "order_id",
            "source_table": "orders",
            "source_ref": ORDER,
            "field": "order_id",
        },
        {
            "label": "Order status",
            "slot": "order_status",
            "source_table": "orders",
            "source_ref": ORDER,
            "field": "status",
        },
    ]


def ctx(
    *,
    amount: str = "4321.09",
    currency: str = "INR",
    status: str = "shipped",
    with_refund: bool = True,
    refund_id: str = REFUND,
    order_id: str = ORDER,
    name: str = NAME,
) -> CustomerContext:
    refund = (
        RefundView(
            refund_id=refund_id,
            amount=amount,
            currency=currency,
            status="approved",
            expected_by=None,
        )
        if with_refund
        else None
    )
    orders = [OrderView(order_id=order_id, status=status, total="100.00", currency="INR")]
    return CustomerContext(name=name, refund=refund, orders=orders)


def field(item: Any, key: str) -> Any:
    return item[key] if isinstance(item, dict) else getattr(item, key)


def refund_fill(c: CustomerContext | None = None) -> tuple[str, list[Any]] | None:
    template = load_template("refund_approved")
    return fill_draft(skeleton(template), refund_facts(), c or ctx(), template)


def delivery_fill(c: CustomerContext | None = None) -> tuple[str, list[Any]] | None:
    template = load_template("delivery_status")
    return fill_draft(skeleton(template), delivery_facts(), c or ctx(), template)


# ---- slot filling -----------------------------------------------------------------------------


def test_every_refund_slot_is_filled_from_the_live_record() -> None:
    filled = refund_fill()
    assert filled is not None
    body, _ = filled
    assert NAME in body
    assert REFUND in body
    assert "₹4,321.09" in body
    assert "{{" not in body


def test_the_filled_text_comes_from_the_record_not_from_the_stored_wording() -> None:
    first = refund_fill(ctx(name="Quillon Farnsworth", amount="77.50"))
    assert first is not None
    assert "Quillon Farnsworth" in first[0]
    assert "₹77.50" in first[0]
    assert NAME not in first[0]


def test_a_non_rupee_amount_shows_its_currency_code() -> None:
    filled = refund_fill(ctx(currency="USD"))
    assert filled is not None
    assert "USD 4,321.09" in filled[0]


def test_each_fact_carries_a_label_a_live_value_and_a_source_reference() -> None:
    filled = refund_fill()
    assert filled is not None
    facts = {field(f, "label"): f for f in filled[1]}
    assert field(facts["Customer name"], "value") == NAME
    assert field(facts["Refund number"], "value") == REFUND
    assert field(facts["Refund amount"], "value") == "₹4,321.09"
    amount_source = field(facts["Refund amount"], "source")
    assert amount_source.startswith(f"refunds {REFUND}")
    assert amount_source.endswith("amount")
    assert field(facts["Customer name"], "source").startswith(f"customers {REF}")


def test_the_facts_keep_the_stored_order() -> None:
    filled = refund_fill()
    assert filled is not None
    assert [field(f, "label") for f in filled[1]] == [
        "Customer name",
        "Refund number",
        "Refund amount",
    ]


def test_a_delivery_draft_says_the_approved_status_word() -> None:
    filled = delivery_fill()
    assert filled is not None
    body, _ = filled
    assert "is shipped" in body
    assert ORDER in body
    without_order = body.replace(ORDER, "")
    assert not re.search(r"\d{4}-\d{2}-\d{2}", without_order)
    assert not re.search(
        r"\b\d{1,2}\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)", without_order
    )


@pytest.mark.parametrize("status", ["placed", "shipped", "delivered"])
def test_each_approved_status_maps_to_its_word(status: str) -> None:
    filled = delivery_fill(ctx(status=status))
    assert filled is not None
    assert f"is {status}." in filled[0]


def test_the_status_fact_shows_the_word_and_names_the_orders_status_field() -> None:
    filled = delivery_fill()
    assert filled is not None
    status_fact = next(f for f in filled[1] if field(f, "label") == "Order status")
    assert field(status_fact, "value") == "shipped"
    assert field(status_fact, "source").endswith("status")
    assert ORDER in field(status_fact, "source")


def test_an_order_status_with_no_approved_word_is_unavailable() -> None:
    assert delivery_fill(ctx(status="lost_in_transit")) is None


# ---- record changed: unavailable ---------------------------------------------------------------


def test_a_refund_that_is_gone_from_the_record_is_unavailable() -> None:
    assert refund_fill(ctx(with_refund=False)) is None


def test_a_refund_with_another_id_than_the_stored_reference_is_unavailable() -> None:
    assert refund_fill(ctx(refund_id="RF-999999")) is None


def test_an_order_that_is_gone_from_the_record_is_unavailable() -> None:
    assert delivery_fill(ctx(order_id="ZR-2026-777777")) is None


def test_a_stored_fact_with_an_unknown_field_is_unavailable_not_an_error() -> None:
    template = load_template("refund_approved")
    facts = refund_facts()
    facts[2] = {**facts[2], "field": "secret_balance"}
    assert fill_draft(skeleton(template), facts, ctx(), template) is None


def test_a_slot_with_no_stored_fact_is_unavailable_not_an_error() -> None:
    template = load_template("refund_approved")
    assert fill_draft(skeleton(template), refund_facts()[:2], ctx(), template) is None


# ---- grounding again ---------------------------------------------------------------------------


def test_the_filled_refund_text_passes_the_grounding_check_against_the_same_record() -> None:
    filled = refund_fill()
    assert filled is not None
    allowed = Allowed(
        amounts={ctx().refund.amount},  # type: ignore[union-attr]
        ids={REFUND, ORDER},
        names={NAME},
        currency="INR",
    )
    assert grounding_check(filled[0], allowed).passed


def test_the_filled_text_fails_the_grounding_check_when_the_record_does_not_hold_it() -> None:
    filled = refund_fill()
    assert filled is not None
    other = Allowed(amounts=set(), ids={REFUND}, names={NAME}, currency="INR")
    assert not grounding_check(filled[0], other).passed


# ---- shape of the module -----------------------------------------------------------------------


def test_the_view_module_imports_nothing_from_effects_or_a_send_client() -> None:
    path = ROOT / "src" / "zyrox" / "compose" / "view.py"
    banned = ("zyrox.effects", "smtplib", "boto3", "botocore", "googleapiclient", "aiosmtplib")
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names |= {f"{node.module}.{a.name}" for a in node.names}
    assert {n for n in names for b in banned if n == b or n.startswith(b + ".")} == set()


def test_the_approved_templates_folder_is_where_views_read_from() -> None:
    assert (REPLIES_DIR / "refund_approved.yaml").is_file()
