"""The `compose` job: draft a reply from the customer's record, or send the mail to a person.

Nothing is sent here (ADR-0025, ADR-0026). The pure core (`precheck`, `build_outcome`) has no input
or output; `make_handler` does the database and customer-system work around it. The record is
read live, read-only and kept in memory: only ids, codes and the approved wording with `{{slot}}`
tokens are stored. No customer value reaches a row, an audit event or a log line. If the customer
system cannot be reached the job waits 5 minutes and writes nothing; it never uses old data.

`manifest_id` is not recorded: release manifests do not exist yet (ADR-0026). The audit row carries
the policy version and the template version instead.
"""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from zyrox.compose.tables import Action, Plan, plan_for_intent
from zyrox.compose.templates import (
    REPLIES_DIR,
    Template,
    TemplateNotApproved,
    lint_template,
    load_template,
    render,
    skeleton,
)
from zyrox.customer.connector import open_connector
from zyrox.customer.context import CustomerContext, fetch_context
from zyrox.customer.panel import Opener, link_info
from zyrox.guardrails.grounding import Allowed, grounding_check
from zyrox.policy.engine import decide
from zyrox.policy.loader import PolicyDecision, PolicyDoc
from zyrox.policy.store import ensure_policy, record_decision
from zyrox.queue import Handler, Job, PermanentError
from zyrox.queue.jobs import DeferredError

KIND = "compose"
COMPOSE_INTENTS = ("REFUND_STATUS", "ORDER_STATUS", "DELIVERY_ISSUE")
RETRY_DELAY = timedelta(minutes=5)
CENTS = Decimal("0.01")
NO_MATCH = "no_match"
log = logging.getLogger("zyrox.compose")

REASON_TEXT: dict[str, str] = {
    "within_policy": "Within the rules, so a draft was written from the customer's record.",
    "sensitive_topic": "This topic always goes to a person.",
    "needs_person": "The message was flagged for a person.",
    "no_policy": "No complete rule covers this topic.",
    "rule_person": "The rule for this topic sends it to a person.",
    "low_confidence": "Confidence is below the minimum for this topic.",
    "amount_missing": "The amount is not known, so a person checks it.",
    "amount_over_limit": "The amount is above the limit for this topic.",
    "currency_mismatch": "The currency differs from the policy currency.",
    "no_match": "No customer record is linked to this message.",
    "not_verified": "The customer match is not verified, so a person checks it.",
    "delivery_issue": "A delivery problem always goes to a person.",
    "refund_overdue": "The refund date has passed, so a person checks it.",
    "refund_rejected": "The refund was rejected, so a person writes the reply.",
    "unknown_status": "The status in the customer record has no approved wording.",
    "no_refund_found": "No refund was found in the customer record.",
    "order_ambiguous": "The order could not be chosen from the mail and the record.",
    "no_order_found": "No order was found in the customer record.",
    "template_not_approved": "The reply wording is not approved.",
    "template_invalid": "The reply wording failed its safety checks.",
    "grounding_failed": "The draft stated something that is not in the customer record.",
}
FALLBACK_TEXT = "A person needs to look at this message."

# slot -> (table, field, label); the value itself is never stored, only these references.
SLOT_SOURCES: dict[str, tuple[str, str, str]] = {
    "customer_name": ("customers", "name", "Customer name"),
    "refund_id": ("refunds", "refund_id", "Refund number"),
    "refund_amount": ("refunds", "amount", "Refund amount"),
    "order_id": ("orders", "order_id", "Order number"),
    "order_status": ("orders", "status", "Order status"),
}


class Inputs(BaseModel):
    """What the classifier and the link say. Ids, flags and numbers only."""

    model_config = ConfigDict(frozen=True)

    intent: str
    topic: str
    confidence: float
    needs_person: bool
    linked: bool
    verified: bool
    order_ids: list[str]
    customer_ref: str | None = None


class Outcome(BaseModel):
    """The decision. The only record values here are ids in `facts[].source_ref`."""

    model_config = ConfigDict(frozen=True)

    mode: Literal["draft", "person"]
    reason_code: str
    reason_text: str
    policy_version: int
    template_id: str | None = None
    template_version: int | None = None
    body_template: str | None = None
    facts: list[dict[str, str]] = []
    checks: list[dict[str, object]] = []
    unmatched_kinds: list[str] = []


def _person(version: int, code: str, kinds: list[str] | None = None) -> Outcome:
    return Outcome(
        mode="person",
        reason_code=code,
        reason_text=REASON_TEXT.get(code, FALLBACK_TEXT),
        policy_version=version,
        unmatched_kinds=kinds or [],
    )


def precheck(doc: PolicyDoc, version: int, inp: Inputs) -> Outcome | None:
    """Decide what needs no lookup. None means: go on and ask the customer system."""
    if not inp.linked:
        return _person(version, NO_MATCH)
    if not inp.verified:
        return _person(version, "not_verified")
    result = decide(
        doc,
        version,
        topic=inp.topic,
        intent=inp.intent,
        confidence=inp.confidence,
        needs_person=inp.needs_person,
        amount=Decimal(0),
        currency=doc.currency,
    )
    if inp.intent == "DELIVERY_ISSUE":
        flagged = result.reason_code in ("sensitive_topic", "needs_person")
        return _person(version, result.reason_code if flagged else "delivery_issue")
    return _person(version, result.reason_code) if result.mode == "person" else None


def money(amount: Decimal, currency: str) -> str:
    shown = f"{amount.quantize(CENTS):,.2f}"
    return f"₹{shown}" if currency == "INR" else f"{currency} {shown}"


def resolve_slots(plan: Plan, ctx: CustomerContext) -> dict[str, str]:
    """The text for each slot, taken from the record. Raises KeyError for a reference it lacks."""
    refund = ctx.refund
    values: dict[str, str] = {}
    for slot, ref in plan.slots.items():
        if slot == "order_status":
            values[slot] = ref  # an approved status word, not a record reference
        elif ref == "customers.name":
            values[slot] = ctx.name
        elif ref == "orders.order_id" and plan.order_id is not None:
            values[slot] = plan.order_id
        elif ref == "refunds.refund_id" and refund is not None:
            values[slot] = refund.refund_id
        elif ref == "refunds.amount" and refund is not None:
            values[slot] = money(refund.amount, refund.currency)
        else:
            raise KeyError(ref)
    return values


def _allowed(ctx: CustomerContext, doc: PolicyDoc) -> Allowed:
    ids = {o.order_id for o in ctx.orders}
    amounts: set[Decimal] = set()
    currency = doc.currency
    if ctx.refund is not None:
        ids.add(ctx.refund.refund_id)
        amounts.add(ctx.refund.amount)
        currency = ctx.refund.currency
    return Allowed(amounts=amounts, ids=ids, names={ctx.name}, currency=currency)


def _facts(
    template: Template, plan: Plan, ctx: CustomerContext, customer_ref: str
) -> list[dict[str, str]]:
    refs = {
        "customers": customer_ref,
        "refunds": ctx.refund.refund_id if ctx.refund else "",
        "orders": plan.order_id or "",
    }
    found: list[dict[str, str]] = []
    for slot in template.slots:
        table, field, label = SLOT_SOURCES[slot]
        found.append(
            {
                "label": label,
                "slot": slot,
                "source_table": table,
                "source_ref": refs[table],
                "field": field,
            }
        )
    return found


def _check(gate: str, name: str, passed: bool) -> dict[str, object]:
    return {"gate": gate, "name": name, "passed": passed}


def _template(template_id: str, directory: Path) -> Template | str:
    """The approved template, or the reason code when it cannot be used."""
    try:
        return load_template(template_id, directory)
    except TemplateNotApproved:
        return "template_not_approved"
    except Exception:  # missing file, bad yaml or bad fields: never raise into the job
        return "template_invalid"


def build_outcome(
    doc: PolicyDoc,
    version: int,
    inp: Inputs,
    ctx: CustomerContext,
    *,
    now: datetime,
    templates_dir: Path = REPLIES_DIR,
) -> Outcome:
    """Plan from the record, check the policy, fill the wording and ground it. Any doubt: person."""
    named = list(dict.fromkeys(inp.order_ids))
    if inp.intent == "ORDER_STATUS" and len(named) > 1:
        return _person(version, "order_ambiguous")
    words: dict[str, str] = {}
    if inp.intent == "ORDER_STATUS":
        first = _template("delivery_status", templates_dir)
        if isinstance(first, str):
            return _person(version, first)
        words = first.status_words
    plan = plan_for_intent(
        inp.intent, ctx, now=now, order_id=named[0] if named else None, status_words=words
    )
    if plan is None:
        return _person(version, "no_policy")
    if plan.action is Action.ESCALATE or plan.template is None:
        return _person(version, plan.reason_code or "unknown_status")
    refund = ctx.refund if inp.intent == "REFUND_STATUS" else None
    verdict = decide(
        doc,
        version,
        topic=inp.topic,
        intent=inp.intent,
        confidence=inp.confidence,
        needs_person=inp.needs_person,
        amount=refund.amount if refund else None,
        currency=refund.currency if refund else None,
    )
    if verdict.mode == "person":
        return _person(version, verdict.reason_code)
    template = _template(plan.template, templates_dir)
    if isinstance(template, str):
        return _person(version, template)
    if lint_template(template):
        return _person(version, "template_invalid")
    try:
        filled = render(template, resolve_slots(plan, ctx))
    except Exception:  # an unresolved slot or a value that does not fit the template
        return _person(version, "template_invalid")
    grounded = grounding_check(filled, _allowed(ctx, doc))
    if not grounded.passed:
        return _person(version, "grounding_failed", sorted({f.kind for f in grounded.unknown}))
    return Outcome(
        mode="draft",
        reason_code=verdict.reason_code,
        reason_text=REASON_TEXT["within_policy"],
        policy_version=version,
        template_id=template.id,
        template_version=template.version,
        body_template=skeleton(template),
        facts=_facts(template, plan, ctx, inp.customer_ref or ""),
        checks=[
            _check("G6a", "ownership", True),
            _check("G7", "policy", True),
            _check("lint", "template", True),
            _check("G6b", "grounding", True),
        ],
    )


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _order_ids(entities: Any) -> list[str]:
    found = [
        str(e["value"])
        for e in (entities or [])
        if isinstance(e, dict) and e.get("type") == "order_id" and "value" in e
    ]
    return list(dict.fromkeys(found))


def _write(session: Session, job: Job, message_id: UUID, trace: str, out: Outcome) -> bool:
    """Save the item, the draft and the audit row. False if another run already saved the item."""
    item = session.execute(
        text(
            "insert into review_items (tenant_id, inbound_message_id, reason_code, reason_text,"
            " trace_id) values (:t, :m, :c, :x, :tr)"
            " on conflict (tenant_id, inbound_message_id) do nothing returning id"
        ),
        {
            "t": job.tenant_id,
            "m": message_id,
            "c": out.reason_code,
            "x": out.reason_text,
            "tr": trace,
        },
    ).scalar_one_or_none()
    if item is None:
        return False
    if out.mode == "draft":
        session.execute(
            text(
                "insert into draft_replies (tenant_id, review_item_id, inbound_message_id,"
                " template_id, template_version, body_template, facts, checks, policy_version)"
                " values (:t, :i, :m, :ti, :tv, :b, cast(:f as jsonb), cast(:c as jsonb), :pv)"
                " on conflict do nothing"
            ),
            {
                "t": job.tenant_id,
                "i": item,
                "m": message_id,
                "ti": out.template_id,
                "tv": out.template_version,
                "b": out.body_template,
                "f": json.dumps(out.facts),
                "c": json.dumps(out.checks),
                "pv": out.policy_version,
            },
        )
    return True


def make_handler(
    engine: Engine,
    *,
    opener: Opener = open_connector,
    clock: Callable[[], datetime] = _utc_now,
) -> Handler:
    def handle(session: Session, job: Job) -> None:
        message_id = UUID(str(job.payload["message_id"]))
        row = session.execute(
            text(
                "select m.trace_id, m.from_addr, c.topic, c.intent, c.confidence,"
                " c.needs_person, c.entities, r.id as item"
                " from inbound_messages m"
                " left join classifications c on c.inbound_message_id = m.id"
                " left join review_items r on r.inbound_message_id = m.id"
                " where m.id = :i"
            ),
            {"i": message_id},
        ).one_or_none()
        if row is None:
            raise PermanentError("the message no longer exists")
        if row.item is not None or row.intent not in COMPOSE_INTENTS:
            return  # already decided, not classified, or not a mail this job answers
        version, doc = ensure_policy(session)
        link = link_info(session, message_id)
        inp = Inputs(
            intent=row.intent,
            topic=row.topic,
            confidence=float(row.confidence),
            needs_person=bool(row.needs_person),
            linked=link is not None and link.method != "none" and link.ref is not None,
            verified=link is not None and link.verified,
            order_ids=_order_ids(row.entities),
            customer_ref=link.ref if link is not None else None,
        )
        outcome = precheck(doc, version, inp)
        if outcome is None:
            if link is None or link.ref is None:  # not reachable: precheck needs a link
                outcome = _person(version, NO_MATCH)
            else:
                ctx: CustomerContext | None = None
                try:
                    ctx = fetch_context(opener, link.config, link.ref, str(row.from_addr))
                except LookupError:
                    pass  # the linked record is gone
                except Exception as error:
                    # Never log the error text: it may carry a connection detail.
                    log.warning("compose_deferred id=%s error=%s", message_id, type(error).__name__)
                    raise DeferredError(RETRY_DELAY) from error
                outcome = (
                    _person(version, NO_MATCH)
                    if ctx is None
                    else build_outcome(doc, version, inp, ctx, now=clock())
                )
        trace = str(row.trace_id)
        if not _write(session, job, message_id, trace, outcome):
            return
        record_decision(
            session,
            job.tenant_id,
            message_id,
            PolicyDecision(
                mode=outcome.mode,
                reason_code=outcome.reason_code,
                reason_text=outcome.reason_text,
                policy_version=version,
            ),
            trace_id=trace,
            intent=inp.intent,
            confidence=inp.confidence,
            extra={
                "template_id": outcome.template_id,
                "template_version": outcome.template_version,
                "checks": [{"name": c["name"], "passed": c["passed"]} for c in outcome.checks],
                "unmatched_kinds": outcome.unmatched_kinds,
                # Ids and codes for the Audit screen (never a name or an address).
                "topic": inp.topic,
                **({"customer_ref": inp.customer_ref} if inp.customer_ref else {}),
            },
        )
        log.info(
            "compose_done id=%s mode=%s code=%s", message_id, outcome.mode, outcome.reason_code
        )

    return handle
