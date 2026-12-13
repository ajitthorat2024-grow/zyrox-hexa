# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""M4.5b: the `customer_link` job of one tenant never uses another tenant's source or cache."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.fakes.customer import a_small_world
from tests.integration.conftest import make_person, store  # noqa: F401  (fixtures)
from tests.integration.customer_helpers import add_source, purge
from tests.integration.customer_job_helpers import KIND, enqueue_link, links, new_mail
from tests.integration.helpers import Person
from tests.integration.test_classify import api_uses_the_test_bucket  # noqa: F401  (autouse)
from tests.integration.test_classify_defer import claim_mine
from zyrox.common.storage import ObjectStore
from zyrox.connectors import rest
from zyrox.connectors.base import ChannelAccountRef
from zyrox.customer.cache import TtlCache
from zyrox.customer.connector import CustomerConnector, SourceConfig
from zyrox.customer.service import make_handler
from zyrox.queue import process

ASHA = "asha.rao@mail-1.example"


@dataclass
class Side:
    person: Person
    account: ChannelAccountRef
    source: UUID


@pytest.fixture
def two(
    make_person: Callable[..., Person],
    app_engine: Engine,
    owner_engine: Engine,
) -> Iterator[tuple[Side, Side]]:
    sides: list[Side] = []
    for label in ("A", "B"):
        person = make_person(role="agent")
        account_id, _ = rest.create_account(
            app_engine, person.tenant_id, f"in-{label.lower()}@iso.test"
        )
        source = add_source(
            owner_engine,
            person.tenant_id,
            status="active",
            secret_ref=f"env:QA_SOURCE_{label}",
            name=f"System {label}",
        )
        ref = ChannelAccountRef(account_id, person.tenant_id, "rest", "connected")
        sides.append(Side(person, ref, source))
    yield sides[0], sides[1]
    with owner_engine.begin() as c:
        for side in sides:
            c.execute(
                text("delete from classifications where tenant_id = :t"),
                {"t": side.person.tenant_id},
            )
    purge(owner_engine, [s.person.tenant_id for s in sides])


def run(
    app_engine: Engine,
    owner: Engine,
    store: ObjectStore,
    side: Side,
    message: UUID,
    opened: list[tuple[str, UUID]],
    cache: TtlCache,
) -> str | None:
    def opener(config: SourceConfig) -> CustomerConnector:
        opened.append((config.secret_ref, side.person.tenant_id))
        return a_small_world()

    enqueue_link(owner, side.person.tenant_id, message)
    job = claim_mine(owner, side.person.tenant_id, KIND)
    handler = make_handler(app_engine, store, opener=opener, cache=cache)
    return process(app_engine, job, {KIND: handler})


def test_the_job_for_tenant_a_links_with_tenant_a_source_only(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, two: tuple[Side, Side]
) -> None:
    a, b = two
    message = new_mail(app_engine, owner_engine, store, a.account, ASHA)
    opened: list[tuple[str, UUID]] = []
    assert run(app_engine, owner_engine, store, a, message, opened, TtlCache()) == "done"
    assert opened == [("env:QA_SOURCE_A", a.person.tenant_id)]
    (row,) = links(owner_engine, a.person.tenant_id)
    assert row.customer_source_id == a.source
    assert links(owner_engine, b.person.tenant_id) == []


def test_a_tenant_with_no_active_source_is_not_linked_through_anothers(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, two: tuple[Side, Side]
) -> None:
    a, b = two
    with owner_engine.begin() as c:
        c.execute(
            text("update customer_sources set status = 'failed' where tenant_id = :t"),
            {"t": a.person.tenant_id},
        )
    message = new_mail(app_engine, owner_engine, store, a.account, ASHA)
    opened: list[tuple[str, UUID]] = []
    run(app_engine, owner_engine, store, a, message, opened, TtlCache())
    assert opened == []
    assert links(owner_engine, a.person.tenant_id) == []
    assert links(owner_engine, b.person.tenant_id) == []


def test_each_tenant_asks_its_own_system_even_when_the_same_sender_writes_to_both(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, two: tuple[Side, Side]
) -> None:
    a, b = two
    cache = TtlCache()  # one cache for the process, as in production
    opened: list[tuple[str, UUID]] = []
    first = new_mail(app_engine, owner_engine, store, a.account, ASHA)
    second = new_mail(app_engine, owner_engine, store, b.account, ASHA)
    run(app_engine, owner_engine, store, a, first, opened, cache)
    run(app_engine, owner_engine, store, b, second, opened, cache)
    assert opened == [
        ("env:QA_SOURCE_A", a.person.tenant_id),
        ("env:QA_SOURCE_B", b.person.tenant_id),
    ]
    (row_b,) = links(owner_engine, b.person.tenant_id)
    assert row_b.customer_source_id == b.source


def test_a_job_naming_another_tenants_message_writes_nothing(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, two: tuple[Side, Side]
) -> None:
    a, b = two
    foreign = new_mail(app_engine, owner_engine, store, b.account, ASHA)
    opened: list[tuple[str, UUID]] = []
    status = run(app_engine, owner_engine, store, a, foreign, opened, TtlCache())
    assert status == "dead"  # tenant A cannot see the message: a permanent no-op
    assert opened == []
    assert links(owner_engine, a.person.tenant_id) == []
    assert links(owner_engine, b.person.tenant_id) == []
