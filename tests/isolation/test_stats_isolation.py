# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR D2: the /stats queries read only the signed-in tenant's rows (RLS).

No new table; the new queries read inbound_messages, classifications, spam_verdicts and
review_items. Tenant A never counts tenant B's rows; with no tenant set the counts are zero.
"""

from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.customer_helpers import Pair, pair, purge  # noqa: F401
from tests.integration.helpers import API, Person, sign_in_fully
from tests.integration.review_helpers import add_review_item
from tests.integration.stats_helpers import (
    add_classification,
    add_mail,
    add_verdict,
    ist_at,
)
from zyrox.common.db import tenant_session

COUNTS = {
    "inbound_messages": "select count(*) from inbound_messages",
    "classifications": "select count(*) from classifications",
    "spam_verdicts": "select count(*) from spam_verdicts",
    "review_items": "select count(*) from review_items",
}


def _seed_a_heavy(owner: Engine, pair: Pair) -> None:
    """Tenant A gets 3 extra mails with a classification, a verdict and a review item; B gets 1."""
    for tenant, extra in ((pair.a, 3), (pair.b, 1)):
        for _ in range(extra):
            mail = add_mail(owner, tenant, ist_at(0, 0, 30))
            add_classification(owner, tenant, mail, needs_person=True)
            add_verdict(owner, tenant, mail)
            add_review_item(owner, tenant, mail)


def test_counts_under_a_tenant_see_only_that_tenants_rows(
    app_engine: Engine, owner_engine: Engine, pair: Pair
) -> None:
    _seed_a_heavy(owner_engine, pair)
    with tenant_session(app_engine, pair.a) as s:
        a = {name: s.execute(text(sql)).scalar_one() for name, sql in COUNTS.items()}
    with tenant_session(app_engine, pair.b) as s:
        b = {name: s.execute(text(sql)).scalar_one() for name, sql in COUNTS.items()}
    assert a == {
        "inbound_messages": 4,  # the pair's own message plus 3
        "classifications": 3,
        "spam_verdicts": 3,
        "review_items": 3,
    }
    assert b == {
        "inbound_messages": 2,
        "classifications": 1,
        "spam_verdicts": 1,
        "review_items": 1,
    }


def test_counts_with_no_tenant_set_are_zero(
    app_engine: Engine, owner_engine: Engine, pair: Pair
) -> None:
    _seed_a_heavy(owner_engine, pair)
    with app_engine.connect() as c:
        for name, sql in COUNTS.items():
            assert c.execute(text(sql)).scalar_one() == 0, name


@pytest.fixture
def two_desks(
    make_person: Callable[..., Person], owner_engine: Engine
) -> Iterator[tuple[tuple[Person, TestClient], tuple[Person, TestClient]]]:
    one, two = make_person(role="admin"), make_person(role="admin")
    a, b = TestClient(app), TestClient(app)
    sign_in_fully(a, one)
    sign_in_fully(b, two)
    try:
        yield (one, a), (two, b)
    finally:
        purge(owner_engine, [one.tenant_id, two.tenant_id])


def test_the_stats_endpoints_never_mix_two_tenants(
    owner_engine: Engine,
    two_desks: tuple[tuple[Person, TestClient], tuple[Person, TestClient]],
) -> None:
    (one, client_a), (two, client_b) = two_desks
    for tenant, extra in ((one.tenant_id, 3), (two.tenant_id, 1)):
        for _ in range(extra):
            mail = add_mail(owner_engine, tenant, ist_at(0, 0, 30))
            add_classification(owner_engine, tenant, mail, needs_person=True)
            add_verdict(owner_engine, tenant, mail)
            add_review_item(owner_engine, tenant, mail)
    for client, expected in ((client_a, 3), (client_b, 1)):
        overview = client.get(f"{API}/stats/overview", params={"range": "30d"}).json()
        outcomes = client.get(f"{API}/stats/outcomes", params={"range": "30d"}).json()
        hours = client.get(f"{API}/stats/hourly").json()["hours"]
        assert overview["emails_received"] == expected
        assert overview["waiting_for_approval"] == expected
        assert outcomes["sent_to_person"] == expected
        assert outcomes["blocked"] == expected
        assert sum(h["messages"] for h in hours) == expected
        assert hours[0]["messages"] == expected
