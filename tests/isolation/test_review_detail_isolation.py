# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 5: one tenant can never read another tenant's review item through `GET /review-items/{id}`.

No new table. Plan acceptance 13 and 14 (.claude/reports/plan-pr5-review-detail.md).
"""

from uuid import UUID

from sqlalchemy import Engine

from tests.integration.compose_helpers import (
    SENTINEL_NAME,
    World,
    make_world,  # noqa: F401  (fixture)
    review_items,
    sentinel_system,
)
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.customer_panel_helpers import (
    API,
    Wiring,
    wiring,  # noqa: F401  (fixture)
)
from tests.integration.draft_helpers import Make, client_for, composed

FORBIDDEN = [SENTINEL_NAME, "Zorblat", "4,321", "mail-7.example"]


def item_of(owner: Engine, world: World, message: UUID) -> UUID:
    (row,) = [r for r in review_items(owner, world.tenant) if r.inbound_message_id == message]
    return row.id  # type: ignore[no-any-return]  # Row attributes are untyped Any


def test_tenant_b_gets_404_for_tenant_a_s_item_and_no_customer_lookup_is_made(
    app_engine: Engine, owner_engine: Engine, make_world: Make, wiring: Wiring
) -> None:
    a, b = make_world(), make_world()
    review_a = item_of(
        owner_engine, a, composed(app_engine, owner_engine, a, wiring, sentinel_system())
    )
    response = client_for(b).get(f"{API}/review-items/{review_a}")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    for value in FORBIDDEN:
        assert value not in response.text
    assert wiring.opened == []  # the customer system was never opened for B's request


def test_tenant_a_still_reads_its_own_item_after_b_was_refused(
    app_engine: Engine, owner_engine: Engine, make_world: Make, wiring: Wiring
) -> None:
    a, b = make_world(), make_world()
    review_a = item_of(
        owner_engine, a, composed(app_engine, owner_engine, a, wiring, sentinel_system())
    )
    assert client_for(b).get(f"{API}/review-items/{review_a}").status_code == 404
    out = client_for(a).get(f"{API}/review-items/{review_a}")
    assert out.status_code == 200
    assert SENTINEL_NAME in out.json()["draft"]["body"]


def test_each_tenant_sees_only_its_own_record_even_with_the_same_customer_ref(
    app_engine: Engine, owner_engine: Engine, make_world: Make, wiring: Wiring
) -> None:
    a, b = make_world(), make_world()
    # Both use the sentinel customer ref; only the amounts differ.
    review_a = item_of(
        owner_engine, a, composed(app_engine, owner_engine, a, wiring, sentinel_system())
    )
    client_a = client_for(a)  # one sign-in: a second code in the same 30 seconds is a replay
    out_a = client_a.get(f"{API}/review-items/{review_a}").json()  # A's record is cached
    review_b = item_of(
        owner_engine,
        b,
        composed(app_engine, owner_engine, b, wiring, sentinel_system(amount="12.50")),
    )
    out_b = client_for(b).get(f"{API}/review-items/{review_b}").json()
    assert "4,321.09" in out_a["draft"]["body"]
    assert "12.50" in out_b["draft"]["body"] and "4,321.09" not in out_b["draft"]["body"]
    again_a = client_a.get(f"{API}/review-items/{review_a}").json()
    assert "4,321.09" in again_a["draft"]["body"] and "12.50" not in again_a["draft"]["body"]
