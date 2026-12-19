"""PR-C: the review-items list and count read only the signed-in tenant's rows (RLS).

The API-level check (two signed-in tenants) is in tests/integration/test_review_items_list_api.py.
"""

from sqlalchemy import Engine, text

from tests.integration.customer_helpers import Pair, pair  # noqa: F401
from tests.integration.review_helpers import add_review_item
from zyrox.common.db import tenant_session

JOIN = (
    "select r.id from review_items r join inbound_messages m"
    " on m.tenant_id = r.tenant_id and m.id = r.inbound_message_id where r.status = 'pending'"
)


def test_the_list_query_under_a_tenant_returns_only_its_own_items(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    item_a = add_review_item(owner_engine, pair.a, pair.message_a)
    item_b = add_review_item(owner_engine, pair.b, pair.message_b)
    with tenant_session(app_engine, pair.a) as s:
        seen_a = {r.id for r in s.execute(text(JOIN))}
    with tenant_session(app_engine, pair.b) as s:
        seen_b = {r.id for r in s.execute(text(JOIN))}
    assert (seen_a, seen_b) == ({item_a}, {item_b})


def test_the_count_query_under_a_tenant_counts_only_its_own_items(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    add_review_item(owner_engine, pair.a, pair.message_a)
    add_review_item(owner_engine, pair.b, pair.message_b)
    with tenant_session(app_engine, pair.a) as s:
        count = s.execute(text("select count(*) from review_items where status = 'pending'"))
        assert count.scalar_one() == 1


def test_a_list_query_with_no_tenant_set_returns_nothing(
    app_engine: Engine,
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    add_review_item(owner_engine, pair.a, pair.message_a)
    with app_engine.connect() as c:
        assert list(c.execute(text(JOIN))) == []
