# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 4: an escalated item and its message are invisible and untouchable across tenants.

Spec: CLAUDE.md rule 1; plan-pr4-escalate-aiops.md acceptance 9 and 6.
"""

from collections.abc import Callable, Iterator
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.customer_helpers import purge
from tests.integration.fast_helpers import add_account, add_message
from tests.integration.helpers import API, Person, csrf, sign_in_fully
from zyrox.common.db import tenant_session


@pytest.fixture
def two(
    make_person: Callable[..., Person], owner_engine: Engine
) -> Iterator[tuple[Person, Person, UUID, UUID]]:
    a, b = make_person(role="agent"), make_person(role="agent")
    try:
        ma = add_message(owner_engine, a.tenant_id, add_account(owner_engine, a.tenant_id))
        mb = add_message(owner_engine, b.tenant_id, add_account(owner_engine, b.tenant_id))
        yield a, b, ma, mb
    finally:
        with owner_engine.begin() as c:
            for t in (a.tenant_id, b.tenant_id):
                c.execute(text("delete from review_items where tenant_id = :t"), {"t": t})
        purge(owner_engine, [a.tenant_id, b.tenant_id])


def post(client: TestClient, message: UUID) -> int:
    status: int = client.post(
        f"{API}/messages/{message}/escalate", json={"reason": "Check this"}, headers=csrf(client)
    ).status_code
    return status


def test_tenant_b_never_sees_tenant_a_escalated_item(
    two: tuple[Person, Person, UUID, UUID], app_engine: Engine
) -> None:
    a, b, ma, _ = two
    ca, cb = TestClient(app), TestClient(app)
    sign_in_fully(ca, a)
    sign_in_fully(cb, b)
    assert post(ca, ma) == 204
    assert cb.get(f"{API}/review-items").json()["items"] == []
    assert cb.get(f"{API}/review-items/count").json() == {"pending": 0}
    assert len(ca.get(f"{API}/review-items").json()["items"]) == 1
    with tenant_session(app_engine, b.tenant_id) as s:
        assert s.execute(text("select count(*) from review_items")).scalar_one() == 0
    with tenant_session(app_engine, a.tenant_id) as s:
        assert s.execute(text("select count(*) from review_items")).scalar_one() == 1


def test_tenant_b_cannot_escalate_tenant_a_message(
    two: tuple[Person, Person, UUID, UUID], app_engine: Engine
) -> None:
    a, b, ma, mb = two
    cb = TestClient(app)
    sign_in_fully(cb, b)
    assert post(cb, ma) == 404
    with tenant_session(app_engine, a.tenant_id) as s:
        assert s.execute(text("select count(*) from review_items")).scalar_one() == 0
    with tenant_session(app_engine, b.tenant_id) as s:
        assert s.execute(text("select count(*) from review_items")).scalar_one() == 0
    assert mb != ma
