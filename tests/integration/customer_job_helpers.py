"""Helpers for the `customer_link` job tests (M4.5b). Invented senders and bodies only."""

import json
from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from tests.fakes.customer import FakeCustomerSystem
from tests.integration.customer_helpers import add_source, purge
from tests.integration.test_classify import Admin, admin, feed_raw  # noqa: F401  (fixture)
from zyrox.common.storage import ObjectStore
from zyrox.connectors.base import ChannelAccountRef
from zyrox.customer.cache import TtlCache
from zyrox.customer.connector import CustomerConnector, SourceConfig
from zyrox.customer.service import make_handler
from zyrox.queue import Handler

KIND = "customer_link"


def mail(sender: str, body: str) -> bytes:
    return (
        f"From: Invented Sender <{sender}>\r\nTo: support@acme.example\r\n"
        f"Subject: Question about my purchase\r\nMessage-ID: <cl-{uuid4().hex}@example.test>\r\n"
        f"\r\n{body}\r\n"
    ).encode()


def add_classification(
    owner: Engine, tenant: UUID, message: UUID, entities: list[dict[str, str]] | None = None
) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                " entities, confidence, method) values (:t, :m, 'Refunds', 'REFUND', cast(:e as"
                " jsonb), 0.9, 'rule')"
            ),
            {"t": tenant, "m": message, "e": json.dumps(entities or [])},
        )


def new_mail(
    app_engine: Engine,
    owner: Engine,
    store: ObjectStore,
    account: ChannelAccountRef,
    sender: str,
    body: str = "Please help me.",
    entities: list[dict[str, str]] | None = None,
) -> UUID:
    """A preprocessed, classified message (the classification is written directly)."""
    message = feed_raw(app_engine, store, account, mail(sender, body))
    add_classification(owner, account.tenant_id, message, entities)
    return message


def links(owner: Engine, tenant: UUID) -> list[Any]:
    with owner.connect() as c:
        return list(
            c.execute(
                text("select * from customer_links where tenant_id = :t order by created_at"),
                {"t": tenant},
            ).all()
        )


def link_jobs(owner: Engine, tenant: UUID) -> list[Any]:
    with owner.connect() as c:
        return list(
            c.execute(
                text("select * from jobs where tenant_id = :t and kind = :k order by id"),
                {"t": tenant, "k": KIND},
            ).all()
        )


def enqueue_link(owner: Engine, tenant: UUID, message: UUID) -> None:
    """Queue the job by hand, as classify does (dedupe key = message id)."""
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


def handler_for(
    app_engine: Engine,
    store: ObjectStore,
    system: FakeCustomerSystem | None = None,
    cache: TtlCache | None = None,
    seen: list[SourceConfig] | None = None,
) -> Handler:
    """The job handler. With `system` it talks to the in-memory customer system, not a database."""
    if system is None:
        return make_handler(app_engine, store, cache=cache or TtlCache())

    def opener(config: SourceConfig) -> CustomerConnector:
        if seen is not None:
            seen.append(config)
        return system

    return make_handler(app_engine, store, opener=opener, cache=cache or TtlCache())


@pytest.fixture
def active_admin(
    admin: Admin,  # noqa: F811
    owner_engine: Engine,
) -> Iterator[tuple[Admin, UUID]]:
    """The test tenant with one active customer source, cleaned up before the tenant goes."""
    person, _ = admin
    source = add_source(owner_engine, person.tenant_id, status="active")
    yield admin, source
    purge(owner_engine, [person.tenant_id])
