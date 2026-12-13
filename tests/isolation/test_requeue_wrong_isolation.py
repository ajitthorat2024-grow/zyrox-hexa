"""CLS-FIX-c: the wrong-topic re-queue, run as one tenant, never sees or changes another's rows."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from uuid import UUID

import pytest
from sqlalchemy import Engine

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_helpers import add_account
from tests.integration.helpers import Person
from tests.integration.reclassify_helpers import (
    all_jobs_count,
    classify_jobs,
    clean,
    has_classification,
)
from tests.integration.wrong_helpers import add_classified
from zyrox.classify.requeue import find_wrong, requeue_wrong
from zyrox.common.db import tenant_session


@dataclass(frozen=True)
class Pair:
    a: UUID
    b: UUID
    wrong_a: UUID
    wrong_b: UUID


@pytest.fixture
def pair(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Pair]:  # noqa: F811
    one, two = make_person(role="admin"), make_person(role="admin")
    try:
        acc_a = add_account(owner_engine, one.tenant_id)
        acc_b = add_account(owner_engine, two.tenant_id)
        yield Pair(
            one.tenant_id,
            two.tenant_id,
            add_classified(
                owner_engine, one.tenant_id, acc_a, topic="Complaints", label="Delivery"
            ),
            add_classified(
                owner_engine, two.tenant_id, acc_b, topic="Complaints", label="Delivery"
            ),
        )
    finally:
        clean(owner_engine, [one.tenant_id, two.tenant_id])


def test_find_wrong_sees_only_its_own_tenant(app_engine: Engine, pair: Pair) -> None:
    with tenant_session(app_engine, pair.b) as session:
        found = find_wrong(session)
    assert list(found.wrong) == [pair.wrong_b]


def test_requeue_wrong_as_tenant_b_leaves_tenant_a_untouched(
    app_engine: Engine, owner_engine: Engine, pair: Pair
) -> None:
    with tenant_session(app_engine, pair.b) as session:
        assert requeue_wrong(session, pair.b).queued == 1
    assert has_classification(owner_engine, pair.wrong_a)
    assert classify_jobs(owner_engine, pair.wrong_a) == []
    assert all_jobs_count(owner_engine, pair.a) == 0
    assert not has_classification(owner_engine, pair.wrong_b)
    assert all_jobs_count(owner_engine, pair.b) == 1


def test_requeue_wrong_cannot_be_pointed_at_another_tenants_id(
    app_engine: Engine, owner_engine: Engine, pair: Pair
) -> None:
    try:
        with tenant_session(app_engine, pair.b) as session:
            requeue_wrong(session, pair.a)
    except Exception:  # noqa: S110  (either an error or a no-op is acceptable)
        pass
    assert has_classification(owner_engine, pair.wrong_a)
    assert all_jobs_count(owner_engine, pair.a) == 0
