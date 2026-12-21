# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 8: GET /policies/current never shows another tenant's policy (RLS, CLAUDE.md rule 1)."""

import json
from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.helpers import API, Person, sign_in_fully

URL = f"{API}/policies/current"
DOC_A = {
    "version": 5,
    "currency": "INR",
    "sensitive_topics": [],
    "topics": {"OnlyTenantARule": {"mode": "person", "min_confidence": 0.5}},
}


def test_tenant_a_version_5_is_invisible_to_tenant_b_who_gets_the_defaults(
    make_person: Callable[..., Person], owner_engine: Engine
) -> None:
    a, b = make_person(role="admin"), make_person(role="admin")
    try:
        check(a, b, owner_engine)
    finally:
        with owner_engine.begin() as c:
            c.execute(
                text("delete from policies where tenant_id in (:a, :b)"),
                {"a": a.tenant_id, "b": b.tenant_id},
            )


def check(a: Person, b: Person, owner_engine: Engine) -> None:
    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into policies (tenant_id, version, doc, active)"
                " values (:t, 5, cast(:d as jsonb), true)"
            ),
            {"t": a.tenant_id, "d": json.dumps(DOC_A)},
        )
    ca, cb = TestClient(app), TestClient(app)
    sign_in_fully(ca, a)
    sign_in_fully(cb, b)
    own = ca.get(URL).json()
    other = cb.get(URL).json()
    assert own["version"] == 5 and own["topics"][0]["topic"] == "OnlyTenantARule"
    assert other["version"] == 1
    assert "OnlyTenantARule" not in json.dumps(other)
    assert "Refunds" in {t["topic"] for t in other["topics"]}
    with owner_engine.connect() as c:
        rows = c.execute(
            text("select count(*) from policies where tenant_id = :t"), {"t": b.tenant_id}
        ).scalar_one()
    assert rows == 0  # reading wrote nothing for B
