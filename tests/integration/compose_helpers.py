"""Helpers for the M5.2c `compose` job tests. Invented people, reserved example domains only.

Interface assumed (from `.claude/reports/m5-2c-plan.md`; the coder must match, or tell QA):
- Job kind `"compose"`, payload `{"message_id": "<uuid>"}` only, dedupe key = message id.
- `zyrox.compose.service.make_handler(engine, *, opener=open_connector, clock=...)` returns a
  `zyrox.queue.Handler`; `opener(SourceConfig)` returns a `CustomerConnector`.
- It writes `review_items`, `draft_replies` and one `compose.decided` audit row.
"""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from tests.fakes.customer import FakeCustomerSystem, person
from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.customer_helpers import add_link, add_source, purge
from tests.integration.fast_helpers import add_message
from tests.integration.helpers import Person
from tests.integration.test_classify_defer import claim_mine
from zyrox.compose.service import make_handler
from zyrox.connectors import rest
from zyrox.connectors.base import ChannelAccountRef
from zyrox.customer.connector import (
    CustomerConnector,
    OrderRecord,
    RefundRecord,
    SourceConfig,
)
from zyrox.queue import Handler, process

KIND = "compose"
SENTINEL_NAME = "Zorblat Quimby"
SENTINEL_EMAIL = "zorblat.quimby@mail-7.example"
SENTINEL_AMOUNT = "4321.09"
REF = "C91001"
ORDER_A = "ZR-2026-009101"
ORDER_B = "ZR-2026-009102"
REFUND_ID = "RF-009101"
Opened = list[SourceConfig]


@dataclass(frozen=True)
class World:
    person: Person
    account: ChannelAccountRef
    source: UUID

    @property
    def tenant(self) -> UUID:
        return self.person.tenant_id


def _order(order_id: str, status: str) -> OrderRecord:
    return OrderRecord(order_id=order_id, status=status, total=Decimal("100.00"), currency="INR")


def sentinel_system(
    *,
    refund_status: str | None = "approved",
    in_days: int = 7,
    amount: str = SENTINEL_AMOUNT,
    currency: str = "INR",
    orders: dict[str, str] | None = None,
    known: bool = True,
) -> FakeCustomerSystem:
    """One customer with an unmistakable name and email, one order and (optionally) one refund."""
    statuses = orders if orders is not None else {ORDER_A: "shipped"}
    refunds = []
    if refund_status is not None and statuses:
        first = next(iter(statuses))
        refunds = [
            RefundRecord(
                refund_id=REFUND_ID,
                order_id=first,
                amount=Decimal(amount),
                currency=currency,
                status=refund_status,
                requested_at=datetime.now(UTC) - timedelta(days=2),
                expected_by=datetime.now(UTC) + timedelta(days=in_days),
            )
        ]
    return FakeCustomerSystem(
        [person(REF, SENTINEL_EMAIL, "+91 98765 41001", SENTINEL_NAME)] if known else [],
        orders={oid: (REF, _order(oid, st)) for oid, st in statuses.items()},
        refunds=refunds,
    )


@pytest.fixture
def make_world(
    make_person: Callable[..., Person],  # noqa: F811
    app_engine: Engine,
    owner_engine: Engine,
) -> Iterator[Callable[[], World]]:
    """Each call: a new tenant with a mailbox and one active customer source. Cleaned up after."""
    made: list[World] = []

    def make() -> World:
        who = make_person(role="agent")
        account_id, _ = rest.create_account(
            app_engine, who.tenant_id, f"in-{uuid4().hex[:6]}@a.test"
        )
        ref = ChannelAccountRef(account_id, who.tenant_id, "rest", "connected")
        source = add_source(
            owner_engine, who.tenant_id, status="active", name=f"System {uuid4().hex[:6]}"
        )
        world = World(who, ref, source)
        made.append(world)
        return world

    yield make
    tenants = [w.tenant for w in made]
    with owner_engine.begin() as c:
        for tenant in tenants:
            for table in ("draft_replies", "review_items"):
                c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": tenant})  # noqa: S608
    purge(owner_engine, tenants)
    with owner_engine.begin() as c:
        for tenant in tenants:
            for table in ("classifications", "audit_events", "policies"):
                c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": tenant})  # noqa: S608


@pytest.fixture
def world(make_world: Callable[[], World]) -> World:
    return make_world()


def add_classification(
    owner: Engine,
    tenant: UUID,
    message: UUID,
    *,
    topic: str = "Refunds",
    intent: str = "REFUND_STATUS",
    confidence: float = 0.92,
    needs_person: bool = False,
    entities: list[dict[str, str]] | None = None,
) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                " entities, confidence, method, needs_person) values (:t, :m, :topic, :i,"
                " cast(:e as jsonb), :c, 'rule', :n)"
            ),
            {
                "t": tenant,
                "m": message,
                "topic": topic,
                "i": intent,
                "e": json.dumps(entities or []),
                "c": confidence,
                "n": needs_person,
            },
        )


def add_mail(
    owner: Engine,
    w: World,
    *,
    sender: str = SENTINEL_EMAIL,
    link: tuple[str, str | None, bool] | None = ("email", REF, True),
    classify: bool = True,
    **classification: Any,
) -> UUID:
    """A ready message with a classification and (optionally) a customer link. No mail body."""
    message = add_message(owner, w.tenant, w.account.id)
    with owner.begin() as c:
        c.execute(
            text("update inbound_messages set from_addr = :a, trace_id = :tr where id = :m"),
            {"a": sender, "tr": f"trace-{uuid4().hex[:12]}", "m": message},
        )
    if classify:
        add_classification(owner, w.tenant, message, **classification)
    if link is not None:
        method, ref, verified = link
        add_link(owner, w.tenant, message, w.source, method=method, ref=ref, verified=verified)
    return message


def handler_for(
    app_engine: Engine,
    system: FakeCustomerSystem,
    opened: Opened | None = None,
    clock: Callable[[], datetime] | None = None,
) -> Handler:
    def opener(config: SourceConfig) -> CustomerConnector:
        if opened is not None:
            opened.append(config)
        return system

    if clock is None:
        return make_handler(app_engine, opener=opener)
    return make_handler(app_engine, opener=opener, clock=clock)


def enqueue_compose(owner: Engine, tenant: UUID, message: UUID) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into jobs (tenant_id, kind, payload, dedupe_key) values (:t, :k,"
                " cast(:p as jsonb), :d) on conflict do nothing"
            ),
            {
                "t": tenant,
                "k": KIND,
                "p": json.dumps({"message_id": str(message)}),
                "d": str(message),
            },
        )


def run_compose(
    app_engine: Engine,
    owner: Engine,
    w: World,
    message: UUID,
    system: FakeCustomerSystem,
    opened: Opened | None = None,
) -> str | None:
    enqueue_compose(owner, w.tenant, message)
    job = claim_mine(owner, w.tenant, KIND)
    return process(app_engine, job, {KIND: handler_for(app_engine, system, opened)})


def rows(owner: Engine, sql: str, tenant: UUID, **params: Any) -> list[Any]:
    with owner.connect() as c:
        return list(c.execute(text(sql), {"t": tenant, **params}).all())


def review_items(owner: Engine, tenant: UUID) -> list[Any]:
    return rows(
        owner, "select * from review_items where tenant_id = :t order by created_at", tenant
    )


def drafts(owner: Engine, tenant: UUID) -> list[Any]:
    return rows(
        owner, "select * from draft_replies where tenant_id = :t order by created_at", tenant
    )


def decided(owner: Engine, tenant: UUID) -> list[Any]:
    return rows(
        owner,
        "select * from audit_events where tenant_id = :t and action = 'compose.decided'"
        " order by id",
        tenant,
    )


def outbox_count(owner: Engine, tenant: UUID) -> int:
    """Rows in `effect_outbox` for the tenant (0 while the table does not exist yet)."""
    with owner.connect() as c:
        if c.execute(text("select to_regclass('public.effect_outbox')")).scalar() is None:
            return 0
        return int(
            c.execute(
                text("select count(*) from effect_outbox where tenant_id = :t"), {"t": tenant}
            ).scalar_one()
        )


def compose_jobs(owner: Engine, tenant: UUID) -> list[Any]:
    return rows(
        owner, "select * from jobs where tenant_id = :t and kind = 'compose' order by id", tenant
    )
