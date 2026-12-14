# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""M5.2d: one tenant can never read another tenant's draft through `GET /messages/{id}/draft`.

The tables already have their own isolation tests; this is the read path of the new endpoint and
of `zyrox.compose.view.load_draft_view` (acceptance 9).
"""

from sqlalchemy import Engine

from tests.integration.compose_helpers import (
    SENTINEL_NAME,
    add_mail,
    make_world,  # noqa: F401  (fixture)
    sentinel_system,
)
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.customer_panel_helpers import (
    Wiring,
    wiring,  # noqa: F401  (fixture)
)
from tests.integration.draft_helpers import Make, client_for, composed, draft_url, get_draft
from zyrox.common.db import tenant_session
from zyrox.compose.view import load_draft_view

FORBIDDEN = [SENTINEL_NAME, "Zorblat", "4,321", "mail-7.example"]


def test_tenant_b_gets_404_for_tenant_a_s_message_and_no_draft_text(
    app_engine: Engine, owner_engine: Engine, make_world: Make, wiring: Wiring
) -> None:
    a, b = make_world(), make_world()
    message_a = composed(app_engine, owner_engine, a, wiring, sentinel_system())
    assert SENTINEL_NAME in get_draft(client_for(a), message_a)["body"]  # now cached

    response = client_for(b).get(draft_url(message_a))
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    for value in FORBIDDEN:
        assert value not in response.text


def test_tenant_b_never_gets_tenant_a_s_cached_record_for_its_own_message(
    app_engine: Engine, owner_engine: Engine, make_world: Make, wiring: Wiring
) -> None:
    a, b = make_world(), make_world()
    message_a = composed(app_engine, owner_engine, a, wiring, sentinel_system())
    get_draft(client_for(a), message_a)  # A's record is in the cache
    message_b = add_mail(owner_engine, b)  # B has a message, but no review item
    out = get_draft(client_for(b), message_b)
    assert out["state"] == "none"
    assert out["body"] is None
    assert out["facts"] == []
    assert len(wiring.opened) == 1  # only A's own look opened a customer system


def test_a_tenant_session_of_b_finds_no_view_for_tenant_a_s_message(
    app_engine: Engine, owner_engine: Engine, make_world: Make, wiring: Wiring
) -> None:
    a, b = make_world(), make_world()
    message_a = composed(app_engine, owner_engine, a, wiring, sentinel_system())
    with tenant_session(app_engine, b.tenant) as session:
        view = load_draft_view(
            session,
            message_a,
            opener=wiring.opener,
            cache=wiring.cache,
            tenant_id=b.tenant,
        )
    assert view is None or view.state == "none"
    assert wiring.opened == []


def test_each_tenant_sees_only_its_own_draft_when_both_have_one(
    app_engine: Engine, owner_engine: Engine, make_world: Make, wiring: Wiring
) -> None:
    a, b = make_world(), make_world()
    message_a = composed(app_engine, owner_engine, a, wiring, sentinel_system())
    # Both worlds share one secret ref in the fake wiring, so A is read before B replaces it.
    out_a = get_draft(client_for(a), message_a)
    message_b = composed(
        app_engine,
        owner_engine,
        b,
        wiring,
        sentinel_system(amount="12.50"),
    )
    out_b = get_draft(client_for(b), message_b)
    assert "4,321.09" in out_a["body"]
    assert "12.50" in out_b["body"]
    assert "4,321.09" not in out_b["body"]
    assert "12.50" not in out_a["body"]
