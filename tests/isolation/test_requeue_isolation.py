"""SYN-FIX-b: the re-queue logic, run as one tenant, cannot see or change another tenant's rows."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from uuid import UUID

import pytest
from sqlalchemy import Engine

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_helpers import add_account, add_message
from tests.integration.helpers import Person
from tests.integration.reclassify_helpers import (
    add_unreachable,
    all_jobs_count,
    classify_jobs,
    clean,
    has_classification,
)
from zyrox.classify.requeue import find_unreachable, requeue
from zyrox.common.db import tenant_session


@dataclass(frozen=True)
class Pair:
    a: UUID
    b: UUID
    unreachable_a: UUID
    never_a: UUID
    unreachable_b: UUID
    never_b: UUID


@pytest.fixture
def pair(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Pair]:  # noqa: F811
    one, two = make_person(role="admin"), make_person(role="admin")
    try:
        acc_a = add_account(owner_engine, one.tenant_id)
        acc_b = add_account(owner_engine, two.tenant_id)
        yield Pair(
            one.tenant_id,
            two.tenant_id,
            add_unreachable(owner_engine, one.tenant_id, acc_a),
            add_message(owner_engine, one.tenant_id, acc_a),
            add_unreachable(owner_engine, two.tenant_id, acc_b),
            add_message(owner_engine, two.tenant_id, acc_b),
        )
    finally:
        clean(owner_engine, [one.tenant_id, two.tenant_id])


def test_find_unreachable_sees_only_its_own_tenant(app_engine: Engine, pair: Pair) -> None:
    with tenant_session(app_engine, pair.b) as session:
        found = find_unreachable(session)
    assert list(found.model_unavailable) == [pair.unreachable_b]
    assert list(found.never_classified) == [pair.never_b]


def test_requeue_as_tenant_b_leaves_tenant_a_untouched(
    app_engine: Engine, owner_engine: Engine, pair: Pair
) -> None:
    with tenant_session(app_engine, pair.b) as session:
        result = requeue(session, pair.b)
    assert (result.model_unavailable, result.never_classified) == (1, 1)
    assert has_classification(owner_engine, pair.unreachable_a)
    assert classify_jobs(owner_engine, pair.unreachable_a) == []
    assert classify_jobs(owner_engine, pair.never_a) == []
    assert all_jobs_count(owner_engine, pair.a) == 0
    assert all_jobs_count(owner_engine, pair.b) == 2


def test_requeue_cannot_be_pointed_at_another_tenants_id(
    app_engine: Engine, owner_engine: Engine, pair: Pair
) -> None:
    # A session scoped to B but told tenant A: it must queue nothing for A (RLS blocks the
    # insert or the select) and must never delete A's classification.
    try:
        with tenant_session(app_engine, pair.b) as session:
            requeue(session, pair.a)
    except Exception:  # noqa: S110  (either an error or a no-op is acceptable)
        pass
    assert has_classification(owner_engine, pair.unreachable_a)
    assert all_jobs_count(owner_engine, pair.a) == 0
