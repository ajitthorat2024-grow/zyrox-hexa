"""Seeding helpers for the customer-lookup tests (M4.5a). Invented ids only, no customer data."""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_helpers import add_account, add_message
from tests.integration.helpers import Person

DEMO_MAPPING: dict[str, Any] = {
    "schema": "retail",
    "customers": {
        "table": "customers",
        "key": "customer_key",
        "email": "email",
        "phone": "phone",
        "name": "name",
    },
    "orders": {
        "table": "orders",
        "key": "order_id",
        "customer": "customer_key",
        "status": "status",
        "total": "total",
        "currency": "currency",
    },
    "refunds": {
        "table": "refunds",
        "key": "refund_id",
        "order": "order_id",
        "amount": "amount",
        "currency": "currency",
        "status": "status",
        "requested_at": "requested_at",
        "expected_by": "expected_by",
    },
}

DEMO_SECRET_REF = "file:demo-customers-reader"  # noqa: S105  (a reference, not a secret)


def add_source(
    owner: Engine,
    tenant: UUID,
    *,
    status: str = "pending",
    secret_ref: str = DEMO_SECRET_REF,
    mapping: dict[str, Any] | None = None,
    name: str = "Invented customer system",
) -> UUID:
    with owner.begin() as c:
        return c.execute(  # type: ignore[no-any-return]  # SQLAlchemy result is untyped
            text(
                "insert into customer_sources (tenant_id, type, display_name, secret_ref, mapping,"
                " status) values (:t, 'postgres', :n, :s, cast(:m as jsonb), :st) returning id"
            ),
            {
                "t": tenant,
                "n": name,
                "s": secret_ref,
                "m": json.dumps(mapping or DEMO_MAPPING),
                "st": status,
            },
        ).scalar_one()


def add_link(
    owner: Engine,
    tenant: UUID,
    message: UUID,
    source: UUID,
    *,
    method: str = "email",
    ref: str | None = "CUST-0001",
    verified: bool = True,
) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into customer_links (message_id, tenant_id, customer_source_id,"
                " customer_ref, match_method, owner_verified) values (:m, :t, :s, :r, :x, :v)"
            ),
            {"m": message, "t": tenant, "s": source, "r": ref, "x": method, "v": verified},
        )


def purge(owner: Engine, tenants: list[UUID]) -> None:
    """Remove what the tests added, children first. Safe to run before the tables exist."""
    with owner.begin() as c:
        for tenant in tenants:
            for table in (
                "customer_links",
                "customer_sources",
                "jobs",
                "inbound_messages",
                "channel_accounts",
            ):
                try:
                    with c.begin_nested():
                        c.execute(
                            text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                            {"t": tenant},
                        )
                except Exception:  # noqa: S110  (table missing before the migration exists)
                    pass


@dataclass(frozen=True)
class Pair:
    a: UUID
    b: UUID
    message_a: UUID
    message_b: UUID
    source_a: UUID
    source_b: UUID


@pytest.fixture
def pair(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Pair]:  # noqa: F811
    """Two tenants, each with a message, a source and a link."""
    one, two = make_person(role="admin"), make_person(role="admin")
    try:
        ids: list[tuple[UUID, UUID]] = []
        for person in (one, two):
            message = add_message(
                owner_engine, person.tenant_id, add_account(owner_engine, person.tenant_id)
            )
            source = add_source(owner_engine, person.tenant_id, name=f"System {uuid4().hex[:6]}")
            add_link(owner_engine, person.tenant_id, message, source)
            ids.append((message, source))
        yield Pair(one.tenant_id, two.tenant_id, ids[0][0], ids[1][0], ids[0][1], ids[1][1])
    finally:
        purge(owner_engine, [one.tenant_id, two.tenant_id])
