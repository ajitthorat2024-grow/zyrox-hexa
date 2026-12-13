"""EVAL-HIST-a: the new `eval_runs` columns stay inside one tenant (RLS).

Tenant B can never read, insert for, update or delete tenant A's run rows, and the backfill's
unique index (tenant_id, created_at) does not collide across tenants.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

import pytest
from sqlalchemy import CursorResult, Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.helpers import Person
from zyrox.common.db import tenant_session

WHEN = datetime(2026, 12, 13, 11, 57, tzinfo=UTC)


def add_run(owner: Engine, tenant: UUID, source: str = "live", when: datetime | None = None) -> int:
    with owner.begin() as c:
        return int(
            c.execute(
                text(
                    "insert into eval_runs (tenant_id, labelled, accuracy, model, prompt_version,"
                    " human_correct, human_total, per_topic, source, created_at)"
                    " values (:t, 10, 0.9, 'qwen3:4b-instruct', 5, 4, 5,"
                    ' cast(\'{"Orders": {"total": 10, "correct": 9}}\' as jsonb), :s,'
                    " coalesce(:w, now())) returning id"
                ),
                {"t": tenant, "s": source, "w": when},
            ).scalar_one()
        )


@pytest.fixture
def two(make_person: Callable[..., Person]) -> tuple[Person, Person]:
    return make_person(role="admin"), make_person(role="admin")


def test_tenant_b_cannot_read_tenant_a_runs(
    app_engine: Engine, owner_engine: Engine, two: tuple[Person, Person]
) -> None:
    a, b = two
    add_run(owner_engine, a.tenant_id)
    with tenant_session(app_engine, b.tenant_id) as session:
        assert (
            session.execute(text("select model, per_topic, confusion from eval_runs")).all() == []
        )
    with tenant_session(app_engine, a.tenant_id) as session:
        assert len(session.execute(text("select id from eval_runs")).all()) == 1


def test_tenant_b_cannot_insert_a_run_for_tenant_a(
    app_engine: Engine, two: tuple[Person, Person]
) -> None:
    a, b = two
    with pytest.raises(DBAPIError), tenant_session(app_engine, b.tenant_id) as session:
        session.execute(
            text(
                "insert into eval_runs (tenant_id, labelled, accuracy, model)"
                " values (:t, 1, 1, 'x')"
            ),
            {"t": a.tenant_id},
        )


def test_tenant_b_cannot_update_or_delete_tenant_a_runs(
    app_engine: Engine, owner_engine: Engine, two: tuple[Person, Person]
) -> None:
    a, b = two
    run = add_run(owner_engine, a.tenant_id)
    with tenant_session(app_engine, b.tenant_id) as session:
        update = cast(
            "CursorResult[Any]",
            session.execute(
                text("update eval_runs set model = 'hacked', human_total = 99 where id = :i"),
                {"i": run},
            ),
        )
        delete = cast(
            "CursorResult[Any]",
            session.execute(text("delete from eval_runs where id = :i"), {"i": run}),
        )
        changed, deleted = update.rowcount, delete.rowcount
    assert (changed, deleted) == (0, 0)
    with owner_engine.connect() as c:
        row = c.execute(
            text("select model, human_total from eval_runs where id = :i"), {"i": run}
        ).one()
    assert (row.model, row.human_total) == ("qwen3:4b-instruct", 5)


def test_the_backfill_index_does_not_collide_across_tenants(
    owner_engine: Engine, two: tuple[Person, Person]
) -> None:
    a, b = two
    add_run(owner_engine, a.tenant_id, "backfill", WHEN)
    add_run(owner_engine, b.tenant_id, "backfill", WHEN)
    with owner_engine.connect() as c:
        n = c.execute(
            text("select count(*) from eval_runs where created_at = :w and tenant_id in (:a, :b)"),
            {"w": WHEN, "a": a.tenant_id, "b": b.tenant_id},
        ).scalar_one()
    assert n == 2


def test_two_backfill_rows_for_one_tenant_and_time_collide(
    owner_engine: Engine, two: tuple[Person, Person]
) -> None:
    a, _ = two
    add_run(owner_engine, a.tenant_id, "backfill", WHEN)
    with pytest.raises(DBAPIError):
        add_run(owner_engine, a.tenant_id, "backfill", WHEN)


def test_the_backfill_command_for_b_leaves_a_untouched(
    owner_engine: Engine, two: tuple[Person, Person]
) -> None:
    from scripts.backfill_eval_runs import main
    from tests.integration.reclassify_helpers import rename_tenant

    a, b = two
    name_b = rename_tenant(owner_engine, b.tenant_id)
    assert main(["--tenant", name_b]) == 0
    with owner_engine.connect() as c:
        counts: dict[UUID, int] = dict(
            c.execute(
                text(
                    "select tenant_id, count(*) from eval_runs where tenant_id in (:a, :b)"
                    " group by tenant_id"
                ),
                {"a": a.tenant_id, "b": b.tenant_id},
            ).all()
        )
    assert counts == {b.tenant_id: 2}
