"""PR 8: `zyrox.policy.store.read_policy(session) -> tuple[int, PolicyDoc]` (read only)."""

import json
from collections.abc import Callable

from sqlalchemy import Engine, text

from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.helpers import Person
from zyrox.common.db import tenant_session
from zyrox.policy.store import read_policy


def test_no_row_returns_the_file_defaults_and_writes_nothing(
    make_person: Callable[..., Person],  # noqa: F811
    app_engine: Engine,
    owner_engine: Engine,
) -> None:
    person = make_person(role="admin")
    with tenant_session(app_engine, person.tenant_id) as s:
        version, doc = read_policy(s)
    assert version == 1 and doc.currency == "INR" and "Refunds" in doc.topics
    with owner_engine.connect() as c:
        n = c.execute(
            text("select count(*) from policies where tenant_id = :t"), {"t": person.tenant_id}
        ).scalar_one()
    assert n == 0


def test_the_active_row_is_returned(
    make_person: Callable[..., Person],  # noqa: F811
    app_engine: Engine,
    owner_engine: Engine,
) -> None:
    person = make_person(role="admin")
    doc = {"version": 3, "currency": "INR", "sensitive_topics": [], "topics": {}}
    with owner_engine.begin() as c:
        for v, active in ((2, False), (3, True)):
            c.execute(
                text(
                    "insert into policies (tenant_id, version, doc, active)"
                    " values (:t, :v, cast(:d as jsonb), :a)"
                ),
                {
                    "t": person.tenant_id,
                    "v": v,
                    "d": json.dumps({**doc, "version": v}),
                    "a": active,
                },
            )
    try:
        with tenant_session(app_engine, person.tenant_id) as s:
            version, got = read_policy(s)
        assert version == 3 and got.topics == {}
    finally:
        with owner_engine.begin() as c:
            c.execute(text("delete from policies where tenant_id = :t"), {"t": person.tenant_id})
