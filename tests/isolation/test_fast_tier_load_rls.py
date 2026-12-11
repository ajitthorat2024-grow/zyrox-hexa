"""M4.4b: `load` never returns another tenant's or the other mailbox type's model."""

from collections.abc import Callable, Iterator
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_route_helpers import crafted_model, insert_model
from tests.integration.helpers import Person
from zyrox.classify.fast import load
from zyrox.common.db import tenant_session


@pytest.fixture
def two(
    make_person: Callable[..., Person],  # noqa: F811 (fixture used as a parameter)
    owner_engine: Engine,
) -> Iterator[tuple[UUID, UUID]]:
    one, other = make_person(role="admin"), make_person(role="admin")
    yield one.tenant_id, other.tenant_id
    with owner_engine.begin() as c:
        for tenant in (one.tenant_id, other.tenant_id):
            c.execute(text("delete from fast_models where tenant_id = :t"), {"t": tenant})


def test_load_returns_the_tenants_own_model_and_never_the_other_tenants(
    app_engine: Engine, owner_engine: Engine, two: tuple[UUID, UUID]
) -> None:
    a, b = two
    insert_model(owner_engine, a, model=crafted_model(("A1", "A2")))
    insert_model(owner_engine, b, version=7, model=crafted_model(("B1", "B2")))
    with tenant_session(app_engine, a) as s:
        got_a = load(s, "company")
    with tenant_session(app_engine, b) as s:
        got_b = load(s, "company")
    assert got_a is not None and got_a.topics == ["A1", "A2"]
    assert got_b is not None and got_b.topics == ["B1", "B2"]


def test_a_tenant_without_a_model_gets_none_even_when_another_tenant_has_one(
    app_engine: Engine, owner_engine: Engine, two: tuple[UUID, UUID]
) -> None:
    a, b = two
    insert_model(owner_engine, b)
    with tenant_session(app_engine, a) as s:
        assert load(s, "company") is None


def test_load_never_returns_the_other_mailbox_types_model(
    app_engine: Engine, owner_engine: Engine, two: tuple[UUID, UUID]
) -> None:
    a, _ = two
    insert_model(
        owner_engine,
        a,
        mailbox_type="personal",
        model=crafted_model(("P1", "P2"), mailbox_type="personal"),
    )
    with tenant_session(app_engine, a) as s:
        assert load(s, "company") is None
        personal = load(s, "personal")
    assert personal is not None and personal.topics == ["P1", "P2"]


def test_load_returns_the_highest_active_version(
    app_engine: Engine, owner_engine: Engine, two: tuple[UUID, UUID]
) -> None:
    a, _ = two
    insert_model(owner_engine, a, version=1, model=crafted_model(("Old1", "Old2")))
    insert_model(owner_engine, a, version=2, model=crafted_model(("New1", "New2")))
    with tenant_session(app_engine, a) as s:
        got = load(s, "company")
    assert got is not None and got.topics == ["New1", "New2"]


def test_with_version_one_active_and_version_two_inactive_load_returns_version_one(
    app_engine: Engine, owner_engine: Engine, two: tuple[UUID, UUID]
) -> None:
    a, _ = two
    insert_model(owner_engine, a, version=1, model=crafted_model(("Old1", "Old2")))
    insert_model(owner_engine, a, version=2, active=False, model=crafted_model(("New1", "New2")))
    with tenant_session(app_engine, a) as s:
        got = load(s, "company")
    assert got is not None and got.topics == ["Old1", "Old2"]


def test_with_no_active_version_load_returns_none(
    app_engine: Engine, owner_engine: Engine, two: tuple[UUID, UUID]
) -> None:
    a, _ = two
    insert_model(owner_engine, a, version=1, active=False)
    insert_model(owner_engine, a, version=2, active=False)
    with tenant_session(app_engine, a) as s:
        assert load(s, "company") is None


def test_a_4a_model_without_a_profile_loads_as_none_until_retrained(
    app_engine: Engine, owner_engine: Engine, two: tuple[UUID, UUID]
) -> None:
    a, _ = two
    insert_model(owner_engine, a, model=crafted_model(with_profile=False))
    with tenant_session(app_engine, a) as s:
        assert load(s, "company") is None


def test_the_loaded_model_carries_its_threshold_blocked_profile_and_embedding_model(
    app_engine: Engine, owner_engine: Engine, two: tuple[UUID, UUID]
) -> None:
    a, _ = two
    insert_model(
        owner_engine,
        a,
        threshold=0.93,
        model=crafted_model(blocked=["Billing"], embedding_model="bge-m3"),
    )
    with tenant_session(app_engine, a) as s:
        got = load(s, "company")
    assert got is not None
    assert got.threshold == pytest.approx(0.93)
    assert got.blocked == frozenset({"Billing"})
    assert got.embedding_model == "bge-m3"
    assert got.profile["Delivery"]["intent"] == "DELIVERY_ISSUE"
