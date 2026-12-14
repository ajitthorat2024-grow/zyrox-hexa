"""M5.1: `policies` stays inside one tenant (RLS, ADR-0025, CLAUDE.md rule 1)."""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.helpers import Person
from zyrox.common.db import tenant_session
from zyrox.policy.store import ensure_policy

DOC = {"version": 1, "currency": "INR", "sensitive_topics": [], "topics": {}}


@dataclass(frozen=True)
class Pair:
    a: UUID
    b: UUID
    policy_a: UUID
    policy_b: UUID


@pytest.fixture
def pair(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Pair]:  # noqa: F811
    one, two = make_person(role="admin"), make_person(role="admin")
    ids: list[UUID] = []
    try:
        with owner_engine.begin() as c:
            for person in (one, two):
                ids.append(
                    c.execute(
                        text(
                            "insert into policies (tenant_id, version, doc, active)"
                            " values (:t, 1, cast(:d as jsonb), true) returning id"
                        ),
                        {"t": person.tenant_id, "d": json.dumps(DOC)},
                    ).scalar_one()
                )
        yield Pair(one.tenant_id, two.tenant_id, ids[0], ids[1])
    finally:
        with owner_engine.begin() as c:
            c.execute(
                text("delete from policies where tenant_id in (:a, :b)"),
                {"a": one.tenant_id, "b": two.tenant_id},
            )


def test_a_tenant_sees_only_its_own_policies(app_engine: Engine, pair: Pair) -> None:
    with tenant_session(app_engine, pair.a) as s:
        own = s.execute(text("select count(*) from policies")).scalar_one()
        other = s.execute(
            text("select count(*) from policies where tenant_id = :b"), {"b": pair.b}
        ).scalar_one()
        by_id = s.execute(
            text("select count(*) from policies where id = :i"), {"i": pair.policy_b}
        ).scalar_one()
    assert (own, other, by_id) == (1, 0, 0)


def test_no_tenant_set_means_no_rows(app_engine: Engine, pair: Pair) -> None:
    with app_engine.connect() as c:
        assert c.execute(text("select count(*) from policies")).scalar_one() == 0


def test_a_tenant_cannot_insert_a_policy_for_another_tenant(app_engine: Engine, pair: Pair) -> None:
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(app_engine, pair.a) as s,
    ):
        s.execute(
            text(
                "insert into policies (tenant_id, version, doc, active)"
                " values (:t, 2, cast(:d as jsonb), false)"
            ),
            {"t": pair.b, "d": json.dumps(DOC)},
        )


def test_a_tenant_can_insert_its_own_policy(app_engine: Engine, pair: Pair) -> None:
    with tenant_session(app_engine, pair.a) as s:
        s.execute(
            text(
                "insert into policies (tenant_id, version, doc, active)"
                " values (:t, 2, cast(:d as jsonb), false)"
            ),
            {"t": pair.a, "d": json.dumps(DOC)},
        )
    with tenant_session(app_engine, pair.a) as s:
        assert s.execute(text("select count(*) from policies")).scalar_one() == 2


def test_the_seed_for_one_tenant_never_reads_or_writes_the_other(
    app_engine: Engine, owner_engine: Engine, pair: Pair
) -> None:
    with tenant_session(app_engine, pair.b) as s:
        version, doc = ensure_policy(s)
    assert version == 1
    assert doc.currency == "INR"
    assert doc.topics == {}  # B's own stored row, not the file and not A's
    with owner_engine.connect() as c:
        n = c.execute(
            text("select count(*) from policies where tenant_id in (:a, :b)"),
            {"a": pair.a, "b": pair.b},
        ).scalar_one()
    assert n == 2


@pytest.mark.parametrize(
    "change",
    [
        "update policies set doc = '{}'::jsonb where id = :i",
        "update policies set tenant_id = :a where id = :i",
        "delete from policies where id = :i",
    ],
)
def test_a_tenant_cannot_change_or_delete_another_tenants_policy(
    app_engine: Engine, owner_engine: Engine, pair: Pair, change: str
) -> None:
    try:
        with tenant_session(app_engine, pair.a) as s:
            s.execute(text(change), {"i": pair.policy_b, "a": pair.a})
    except DBAPIError:
        pass  # refused outright (no update or delete right, or row-level security)
    with owner_engine.connect() as c:
        row = c.execute(
            text("select tenant_id, doc from policies where id = :i"), {"i": pair.policy_b}
        ).one()
    assert row.tenant_id == pair.b
    assert row.doc == DOC
