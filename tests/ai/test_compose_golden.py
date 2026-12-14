"""M5.2c golden eval: the compose decision on synthetic records (ADR-0026). No database, no model.

Every case in `evals/compose/golden.yaml` runs `precheck` then `build_outcome`. Planted inventions
(a wrong amount, id, name, date or extra number) must end with a person; a draft is re-checked here
with `grounding_check` by code that does not use `resolve_slots`, so the two cannot share a bug.
"""

import shutil
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from zyrox.compose import service
from zyrox.compose.service import Inputs, Outcome, build_outcome, precheck
from zyrox.compose.templates import REPLIES_DIR, load_template, render
from zyrox.customer.context import CustomerContext, OrderView
from zyrox.customer.panel import RefundView
from zyrox.guardrails.grounding import Allowed, grounding_check
from zyrox.policy.loader import load_policy
from zyrox.policy.store import DEFAULT_FILE

GOLDEN = Path(__file__).resolve().parents[2] / "evals" / "compose" / "golden.yaml"
NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
DOC = load_policy(DEFAULT_FILE)
CASES: list[dict[str, Any]] = yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))["cases"]
PLANTED = [c for c in CASES if "plant" in c or ("tamper" in c and not c["tamper"].get("unapprove"))]
INTENTS = ("REFUND_STATUS", "ORDER_STATUS", "DELIVERY_ISSUE")


def make_inputs(raw: dict[str, Any]) -> Inputs:
    base: dict[str, Any] = {
        "needs_person": False,
        "linked": True,
        "verified": True,
        "order_ids": [],
    }
    return Inputs(**{**base, **raw})


def make_context(raw: dict[str, Any]) -> CustomerContext:
    refund = None
    if raw.get("refund"):
        r = raw["refund"]
        refund = RefundView(
            refund_id=r["id"],
            amount=Decimal(r["amount"]),
            currency=r["currency"],
            status=r["status"],
            expected_by=NOW + timedelta(days=int(r["in_days"])),
        )
    orders = [
        OrderView(order_id=o["id"], status=o["status"], total=Decimal("100.00"), currency="INR")
        for o in raw.get("orders", [])
    ]
    return CustomerContext(name=raw["name"], refund=refund, orders=orders)


def templates_for(case: dict[str, Any], directory: Path) -> Path:
    for name in ("refund_approved", "refund_processing", "delivery_status"):
        shutil.copy(REPLIES_DIR / f"{name}.yaml", directory / f"{name}.yaml")
    tamper = case.get("tamper")
    if tamper:
        path = directory / f"{tamper['template']}.yaml"
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if tamper.get("unapprove"):
            raw["approved_by"] = ""
        else:
            assert tamper["find"] in raw["body"], "the golden case no longer matches the template"
            raw["body"] = raw["body"].replace(tamper["find"], tamper["replace"])
        path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    return directory


def run_case(
    case: dict[str, Any], directory: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Outcome, CustomerContext, Inputs]:
    inp = make_inputs(case["inputs"])
    context = make_context(case["record"])
    plant = case.get("plant")
    if plant:
        real = service.resolve_slots

        def planted(plan: Any, ctx: CustomerContext) -> dict[str, str]:
            return {**real(plan, ctx), plant["slot"]: plant["value"]}

        monkeypatch.setattr(service, "resolve_slots", planted)
    early = precheck(DOC, 1, inp)
    if early is not None:
        return early, context, inp
    out = build_outcome(DOC, 1, inp, context, now=NOW, templates_dir=templates_for(case, directory))
    return out, context, inp


def money(amount: Decimal, currency: str) -> str:
    text = f"{amount:,.2f}"
    return f"₹{text}" if currency == "INR" else f"{currency} {text}"


def independent_text(out: Outcome, context: CustomerContext, inp: Inputs, directory: Path) -> str:
    """Fill the stored wording from the record directly, without `resolve_slots`."""
    assert out.template_id is not None
    template = load_template(out.template_id, directory)
    assert out.body_template == template.body
    values: dict[str, str] = {"customer_name": context.name}
    if context.refund is not None:
        values["refund_id"] = context.refund.refund_id
        values["refund_amount"] = money(context.refund.amount, context.refund.currency)
    chosen = next(
        (o for o in context.orders if o.order_id in inp.order_ids),
        context.orders[0] if context.orders else None,
    )
    if chosen is not None:
        values["order_id"] = chosen.order_id
        values["order_status"] = template.status_words.get(chosen.status, "")
    return render(template, {slot: values[slot] for slot in template.slots})


def allowed_for(context: CustomerContext) -> Allowed:
    ids = {o.order_id for o in context.orders}
    amounts: set[Decimal] = set()
    currency = "INR"
    if context.refund is not None:
        ids.add(context.refund.refund_id)
        amounts.add(context.refund.amount)
        currency = context.refund.currency
    return Allowed(amounts=amounts, ids=ids, names={context.name}, currency=currency)


# ---- the set itself --------------------------------------------------------------------------


def test_the_golden_set_is_big_enough_and_has_unique_ids() -> None:
    assert len(CASES) >= 24
    assert len({c["id"] for c in CASES}) == len(CASES)


def test_the_golden_set_covers_drafts_people_and_every_intent() -> None:
    modes = {c["expect"]["mode"] for c in CASES}
    assert modes == {"draft", "person"}
    assert {c["inputs"]["intent"] for c in CASES} == set(INTENTS)
    assert sum(c["expect"]["mode"] == "draft" for c in CASES) >= 6


def test_there_are_at_least_eight_planted_inventions() -> None:
    assert len(PLANTED) >= 8


def test_the_golden_set_holds_only_reserved_domains_and_invented_ids() -> None:
    text = GOLDEN.read_text(encoding="utf-8")
    assert "@" not in text


# ---- 20. every case ends where the file says ---------------------------------------------------


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_each_case_ends_with_the_expected_mode_reason_and_template(
    case: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out, _, _ = run_case(case, tmp_path, monkeypatch)
    expect = case["expect"]
    assert out.mode == expect["mode"]
    if expect["mode"] == "person":
        assert out.reason_code == expect["reason_code"]
        assert out.body_template is None
        assert out.template_id is None or expect["reason_code"] == "grounding_failed"
    else:
        assert out.template_id == expect["template_id"]
        assert out.body_template


# ---- 21. planted inventions never become a draft ----------------------------------------------


@pytest.mark.parametrize("case", PLANTED, ids=lambda c: c["id"])
def test_a_planted_invention_never_becomes_a_draft(
    case: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out, _, _ = run_case(case, tmp_path, monkeypatch)
    assert out.mode == "person"
    assert out.body_template is None
    expected = "grounding_failed" if "plant" in case else "template_invalid"
    assert out.reason_code == expected
    if expected == "grounding_failed":
        assert out.unmatched_kinds


def test_no_planted_case_is_expected_to_be_a_draft() -> None:
    assert all(c["expect"]["mode"] == "person" for c in PLANTED)


# ---- 22. zero ungrounded drafts ---------------------------------------------------------------


@pytest.mark.parametrize(
    "case", [c for c in CASES if c["expect"]["mode"] == "draft"], ids=lambda c: c["id"]
)
def test_every_draft_passes_an_independent_grounding_check(
    case: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out, context, inp = run_case(case, tmp_path, monkeypatch)
    assert out.mode == "draft"
    text = independent_text(out, context, inp, REPLIES_DIR)
    result = grounding_check(text, allowed_for(context))
    assert result.passed, [f.kind for f in result.unknown]


def test_the_independent_check_would_catch_a_wrong_amount() -> None:
    context = make_context(
        {
            "name": "Asha Rao",
            "refund": {
                "id": "RF-000301",
                "amount": "100.00",
                "currency": "INR",
                "status": "approved",
                "in_days": 5,
            },
        }
    )
    assert not grounding_check(
        "Hello Asha Rao, refund RF-000301 for ₹101.00.", allowed_for(context)
    ).passed
    assert grounding_check(
        "Hello Asha Rao, refund RF-000301 for ₹100.00.", allowed_for(context)
    ).passed
