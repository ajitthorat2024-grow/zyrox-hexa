"""Helpers for the M5.2d draft endpoint tests (`GET /api/v1/messages/{id}/draft`).

The API is wired to an in-memory customer system and a cache with a clock the test moves, through
the same two dependencies the customer panel tests use. Invented people, reserved domains only.
"""

from collections.abc import Callable
from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.fakes.customer import FakeCustomerSystem
from tests.integration.compose_helpers import World, add_mail, run_compose
from tests.integration.customer_helpers import DEMO_SECRET_REF
from tests.integration.customer_panel_helpers import API, Wiring
from tests.integration.helpers import sign_in_fully

Make = Callable[[], World]


def draft_url(message: UUID | str) -> str:
    return f"{API}/messages/{message}/draft"


def client_for(world: World, owner: Engine | None = None, role: str | None = None) -> TestClient:
    """A client signed in as the world's person (optionally with another role)."""
    if role is not None:
        assert owner is not None
        with owner.begin() as c:
            c.execute(
                text("update users set role = :r where email = :e"),
                {"r": role, "e": world.person.email},
            )
    client = TestClient(app)
    sign_in_fully(client, world.person)
    return client


def composed(
    app_engine: Engine,
    owner: Engine,
    world: World,
    wiring: Wiring,
    system: FakeCustomerSystem,
    **mail: Any,
) -> UUID:
    """A classified, linked mail whose compose job has run; the API will ask `system` live."""
    message = add_mail(owner, world, **mail)
    assert run_compose(app_engine, owner, world, message, system) == "done"
    wiring.systems[DEMO_SECRET_REF] = system
    return message


def get_draft(client: TestClient, message: UUID | str) -> dict[str, Any]:
    response = client.get(draft_url(message))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body
