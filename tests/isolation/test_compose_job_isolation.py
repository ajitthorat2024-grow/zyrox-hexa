# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""M5.2c: the `compose` job stays inside its own tenant (rule 1, ADR-0023, ADR-0026).

The new tables are covered by the M5.2b isolation tests; these go through the job handler.
"""

from collections.abc import Callable

from sqlalchemy import Engine, text

from tests.integration.compose_helpers import (
    Opened,
    World,
    add_mail,
    decided,
    drafts,
    enqueue_compose,
    handler_for,
    make_world,  # noqa: F401  (fixture)
    review_items,
    run_compose,
    sentinel_system,
)
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.test_classify_defer import claim_mine
from zyrox.common.db import tenant_session
from zyrox.queue import process


def count_as(app_engine: Engine, tenant: object, table: str) -> int:
    with tenant_session(app_engine, tenant) as s:  # type: ignore[arg-type]
        return int(s.execute(text(f"select count(*) from {table}")).scalar_one())  # noqa: S608


def test_a_compose_job_of_tenant_a_writes_rows_only_under_tenant_a(
    app_engine: Engine, owner_engine: Engine, make_world: Callable[[], World]
) -> None:
    a, b = make_world(), make_world()
    message = add_mail(owner_engine, a)
    assert run_compose(app_engine, owner_engine, a, message, sentinel_system()) == "done"
    assert len(review_items(owner_engine, a.tenant)) == 1
    assert len(drafts(owner_engine, a.tenant)) == 1
    assert len(decided(owner_engine, a.tenant)) == 1
    assert review_items(owner_engine, b.tenant) == []
    assert drafts(owner_engine, b.tenant) == []
    assert decided(owner_engine, b.tenant) == []


def test_tenant_b_cannot_see_the_items_and_drafts_tenant_a_job_wrote(
    app_engine: Engine, owner_engine: Engine, make_world: Callable[[], World]
) -> None:
    a, b = make_world(), make_world()
    run_compose(app_engine, owner_engine, a, add_mail(owner_engine, a), sentinel_system())
    for table in ("review_items", "draft_replies"):
        assert count_as(app_engine, a.tenant, table) == 1
        assert count_as(app_engine, b.tenant, table) == 0


def test_a_job_of_tenant_b_naming_a_message_of_tenant_a_finds_nothing_and_writes_nothing(
    app_engine: Engine, owner_engine: Engine, make_world: Callable[[], World]
) -> None:
    a, b = make_world(), make_world()
    message_of_a = add_mail(owner_engine, a)
    system = sentinel_system()
    enqueue_compose(owner_engine, b.tenant, message_of_a)
    job = claim_mine(owner_engine, b.tenant, "compose")
    handler = handler_for(app_engine, system)
    assert process(app_engine, job, {"compose": handler}) == "dead"
    assert system.calls == []
    for w in (a, b):
        assert review_items(owner_engine, w.tenant) == []
        assert drafts(owner_engine, w.tenant) == []
        assert decided(owner_engine, w.tenant) == []


def test_each_tenant_gets_its_own_policy_row_when_compose_first_runs(
    app_engine: Engine, owner_engine: Engine, make_world: Callable[[], World]
) -> None:
    a, b = make_world(), make_world()
    run_compose(app_engine, owner_engine, a, add_mail(owner_engine, a), sentinel_system())
    run_compose(app_engine, owner_engine, b, add_mail(owner_engine, b), sentinel_system())
    assert count_as(app_engine, a.tenant, "policies") == 1
    assert count_as(app_engine, b.tenant, "policies") == 1


def test_each_tenants_job_opens_its_customer_source_once(
    app_engine: Engine, owner_engine: Engine, make_world: Callable[[], World]
) -> None:
    a, b = make_world(), make_world()
    opened_a: Opened = []
    opened_b: Opened = []
    run_compose(app_engine, owner_engine, a, add_mail(owner_engine, a), sentinel_system(), opened_a)
    run_compose(app_engine, owner_engine, b, add_mail(owner_engine, b), sentinel_system(), opened_b)
    assert len(opened_a) == 1
    assert len(opened_b) == 1
