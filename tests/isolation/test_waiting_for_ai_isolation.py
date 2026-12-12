"""ADR-0020: another tenant's waiting mail never shows as waiting (or at all) for this tenant."""

from collections.abc import Callable
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from apps.api.main import app
from tests.integration.conftest import make_person, store  # noqa: F401  (fixtures)
from tests.integration.helpers import API, Person, sign_in_fully
from tests.integration.test_classify import (
    PARCEL,
    Admin,
    admin,  # noqa: F401  (the fixture)
    api_uses_the_test_bucket,  # noqa: F401  (autouse fixture)
    feed_raw,
)
from tests.integration.test_classify_defer import down, run_one
from zyrox.common.storage import ObjectStore


def test_tenant_b_does_not_see_tenant_a_waiting_for_the_ai(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,  # noqa: F811
    admin: Admin,  # noqa: F811
    make_person: Callable[..., Person],  # noqa: F811
) -> None:
    person_a, account_a = admin
    message = feed_raw(app_engine, store, account_a, PARCEL % uuid4().hex.encode())
    run_one(app_engine, owner_engine, store, down(), person_a.tenant_id)
    mine = TestClient(app)
    sign_in_fully(mine, person_a)
    assert mine.get(f"{API}/messages/{message}").json()["ai_state"] == "waiting_for_ai"

    other = make_person(role="agent")
    theirs = TestClient(app)
    sign_in_fully(theirs, other)
    assert theirs.get(f"{API}/messages").json()["items"] == []
    assert theirs.get(f"{API}/messages/topic-counts").json() == {"All": 0}
    assert theirs.get(f"{API}/messages/{message}").status_code == 404
