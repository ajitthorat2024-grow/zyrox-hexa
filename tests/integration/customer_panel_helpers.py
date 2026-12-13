"""Helpers for the M4.5c API tests (customer panel on Inbox detail, customer-sources routes).

Interface assumed (the coder must match, or tell QA):
- `apps.api.deps.get_customer_opener()` returns `Callable[[SourceConfig], CustomerConnector]`
  (default `zyrox.customer.connector.open_connector`) and `apps.api.deps.get_customer_cache()`
  returns the process-wide `zyrox.customer.cache.TtlCache`. The tests replace both through
  `app.dependency_overrides`, so the API never opens a real customer database and the 5-minute
  clock can be moved. Message detail and `POST /customer-sources/{id}/test` must use them.
- Invented data only (`tests/fakes/customer.py`), reserved example domains.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.fakes.customer import FakeCustomerSystem
from tests.integration.customer_helpers import add_link, add_source, purge
from tests.integration.customer_job_helpers import new_mail
from tests.integration.helpers import Person, sign_in_fully
from zyrox.common.storage import ObjectStore
from zyrox.connectors import rest
from zyrox.connectors.base import ChannelAccountRef
from zyrox.customer.cache import TtlCache
from zyrox.customer.connector import CustomerConnector, SourceConfig

ASHA = "asha.rao@mail-1.example"
API = "/api/v1"


class Clock:
    """A clock the tests move by hand (the cache's injectable clock)."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class Wiring:
    """What the API was told to use instead of a real customer database."""

    clock: Clock = field(default_factory=Clock)
    systems: dict[str, FakeCustomerSystem] = field(default_factory=dict)  # by secret_ref
    opened: list[SourceConfig] = field(default_factory=list)
    open_error: Exception | None = None

    def __post_init__(self) -> None:
        self.cache = TtlCache(clock=self.clock)

    def opener(self, config: SourceConfig) -> CustomerConnector:
        self.opened.append(config)
        if self.open_error is not None:
            raise self.open_error
        return self.systems[config.secret_ref]


@pytest.fixture
def wiring() -> Iterator[Wiring]:
    from apps.api import deps

    w = Wiring()
    app.dependency_overrides[deps.get_customer_opener] = lambda: w.opener
    app.dependency_overrides[deps.get_customer_cache] = lambda: w.cache
    yield w
    app.dependency_overrides.pop(deps.get_customer_opener, None)
    app.dependency_overrides.pop(deps.get_customer_cache, None)


@dataclass
class Rig:
    person: Person
    account: ChannelAccountRef
    client: TestClient

    @property
    def tenant(self) -> UUID:
        return self.person.tenant_id


@pytest.fixture
def make_rig(
    make_person: Callable[..., Person], app_engine: Engine, owner_engine: Engine
) -> Iterator[Callable[..., Rig]]:
    """A signed-in person of `role` in a fresh tenant with a mailbox; cleaned up afterwards."""
    made: list[UUID] = []

    def make(role: str = "agent") -> Rig:
        person = make_person(role=role)
        made.append(person.tenant_id)
        account_id, _ = rest.create_account(
            app_engine, person.tenant_id, f"in-{uuid4().hex[:6]}@a.test"
        )
        client = TestClient(app)
        sign_in_fully(client, person)
        return Rig(
            person, ChannelAccountRef(account_id, person.tenant_id, "rest", "connected"), client
        )

    yield make
    with owner_engine.begin() as c:
        for tenant in made:
            for table in (
                "customer_links",
                "customer_sources",
                "jobs",
                "corrections",
                "assistant_notes",
                "llm_calls",
                "classifications",
                "spam_verdicts",
                "inbound_messages",
                "channel_accounts",
            ):
                c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": tenant})  # noqa: S608
    purge(owner_engine, made)


def linked_message(
    app_engine: Engine,
    owner: Engine,
    store: ObjectStore,
    rig: Rig,
    source: UUID,
    *,
    sender: str = ASHA,
    method: str = "email",
    ref: str | None = "C90001",
    verified: bool = True,
) -> UUID:
    message = new_mail(app_engine, owner, store, rig.account, sender)
    add_link(owner, rig.tenant, message, source, method=method, ref=ref, verified=verified)
    return message


def customer_of(rig: Rig, message: UUID) -> dict[str, Any] | None:
    response = rig.client.get(f"{API}/messages/{message}")
    assert response.status_code == 200, response.text
    found: dict[str, Any] | None = response.json()["customer"]
    return found


def source_row(owner: Engine, source: UUID) -> Any:
    with owner.connect() as c:
        return c.execute(
            text(
                "select status, readonly_verified_at, customer_count, secret_ref"
                " from customer_sources where id = :i"
            ),
            {"i": source},
        ).one()


__all__ = ["ASHA", "add_source"]
