# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""`scripts/enqueue_customer_links.py`: queue `customer_link` for classified mail with no link.

Spec: for one tenant (default "Demo Retail"), each classified inbound message with no
`customer_links` row gets a `customer_link` job (payload {"message_id": id}, dedupe key = id), only
when the tenant has an active customer source. Counts only are printed. Nothing else is written.
"""

import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, text

from tests.integration.compose_helpers import (
    SENTINEL_EMAIL,
    World,
    add_mail,
    decided,
    make_world,  # noqa: F401  (fixture)
    outbox_count,
    rows,
    world,  # noqa: F401  (fixture)
)
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.reclassify_helpers import rename_tenant
from tests.integration.test_classify import (
    api_uses_the_test_bucket,  # noqa: F401  (autouse fixture)
)
from zyrox.common.config import get_settings


def link_jobs(owner: Engine, tenant: UUID) -> list[Any]:
    return rows(
        owner,
        "select * from jobs where tenant_id = :t and kind = 'customer_link' order by id",
        tenant,
    )


def count(owner: Engine, table: str, tenant: UUID) -> int:
    return len(rows(owner, f"select 1 from {table} where tenant_id = :t", tenant))  # noqa: S608


def unlinked(owner: Engine, w: World, n: int = 1) -> list[UUID]:
    return [add_mail(owner, w, link=None) for _ in range(n)]


def test_the_script_queues_a_link_job_for_each_classified_mail_without_a_link(
    owner_engine: Engine, world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.enqueue_customer_links import main

    name = rename_tenant(owner_engine, world.tenant)
    wanted = unlinked(owner_engine, world, 3)
    assert main(["--tenant", name]) == 0
    jobs = link_jobs(owner_engine, world.tenant)
    assert sorted(j.payload["message_id"] for j in jobs) == sorted(str(m) for m in wanted)
    assert all(j.payload == {"message_id": j.dedupe_key} for j in jobs)
    assert all(j.status == "pending" for j in jobs)
    out = capsys.readouterr().out
    assert re.search(r"queued 3 of 3 messages", out)
    assert SENTINEL_EMAIL not in out


def test_the_script_does_not_queue_mail_that_already_has_a_link(
    owner_engine: Engine, world: World
) -> None:
    from scripts.enqueue_customer_links import main

    name = rename_tenant(owner_engine, world.tenant)
    add_mail(owner_engine, world)  # linked
    add_mail(owner_engine, world, link=("none", None, False))  # a link row with no match
    (fresh,) = unlinked(owner_engine, world)
    assert main(["--tenant", name]) == 0
    assert [j.payload["message_id"] for j in link_jobs(owner_engine, world.tenant)] == [str(fresh)]


def test_the_script_skips_mail_that_is_not_classified_yet(
    owner_engine: Engine, world: World
) -> None:
    from scripts.enqueue_customer_links import main

    name = rename_tenant(owner_engine, world.tenant)
    add_mail(owner_engine, world, link=None, classify=False)
    assert main(["--tenant", name]) == 0
    assert link_jobs(owner_engine, world.tenant) == []


def test_the_script_queues_nothing_without_an_active_customer_source(
    owner_engine: Engine, world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.enqueue_customer_links import main

    name = rename_tenant(owner_engine, world.tenant)
    unlinked(owner_engine, world, 2)
    with owner_engine.begin() as c:
        c.execute(
            text("update customer_sources set status = 'pending' where tenant_id = :t"),
            {"t": world.tenant},
        )
    assert main(["--tenant", name]) == 0
    assert link_jobs(owner_engine, world.tenant) == []
    captured = capsys.readouterr()
    assert captured.out.strip() or captured.err.strip()  # a clear message, not silence
    assert "source" in (captured.out + captured.err).lower()


def test_the_script_queues_nothing_for_a_tenant_with_no_customer_source_at_all(
    owner_engine: Engine, world: World
) -> None:
    from scripts.enqueue_customer_links import main

    name = rename_tenant(owner_engine, world.tenant)
    unlinked(owner_engine, world)
    with owner_engine.begin() as c:
        c.execute(text("delete from customer_sources where tenant_id = :t"), {"t": world.tenant})
    assert main(["--tenant", name]) == 0
    assert link_jobs(owner_engine, world.tenant) == []


def test_running_the_script_twice_queues_no_new_jobs_the_second_time(
    owner_engine: Engine, world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.enqueue_customer_links import main

    name = rename_tenant(owner_engine, world.tenant)
    unlinked(owner_engine, world, 2)
    assert main(["--tenant", name]) == 0
    capsys.readouterr()
    assert main(["--tenant", name]) == 0
    assert "queued 0 " in capsys.readouterr().out
    assert len(link_jobs(owner_engine, world.tenant)) == 2


def test_the_script_writes_nothing_but_jobs(owner_engine: Engine, world: World) -> None:
    from scripts.enqueue_customer_links import main

    name = rename_tenant(owner_engine, world.tenant)
    unlinked(owner_engine, world, 2)
    tables = ("customer_links", "review_items", "draft_replies", "audit_events")
    before = {t: count(owner_engine, t, world.tenant) for t in tables}
    outbox_before = outbox_count(owner_engine, world.tenant)
    assert main(["--tenant", name]) == 0
    assert {t: count(owner_engine, t, world.tenant) for t in tables} == before
    assert outbox_count(owner_engine, world.tenant) == outbox_before
    assert decided(owner_engine, world.tenant) == []


def test_the_script_does_not_queue_another_tenants_mail(
    make_world: Callable[[], World], owner_engine: Engine
) -> None:
    from scripts.enqueue_customer_links import main

    one, two = make_world(), make_world()
    name = rename_tenant(owner_engine, one.tenant)
    rename_tenant(owner_engine, two.tenant)
    (mine,) = unlinked(owner_engine, one)
    unlinked(owner_engine, two, 2)
    assert main(["--tenant", name]) == 0
    assert [j.payload["message_id"] for j in link_jobs(owner_engine, one.tenant)] == [str(mine)]
    assert link_jobs(owner_engine, two.tenant) == []


def test_the_script_refuses_an_unknown_tenant(
    owner_engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.enqueue_customer_links import main

    assert main(["--tenant", "No Such Tenant Anywhere"]) == 1
    assert "No such tenant." in capsys.readouterr().err


def test_an_unreachable_database_exits_1_with_a_clear_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import scripts.enqueue_customer_links as script

    broken = get_settings().model_copy(
        update={
            "migration_database_url": SecretStr("postgresql+psycopg://u:p@127.0.0.1:1/nodb"),
        }
    )
    monkeypatch.setattr(script, "get_settings", lambda: broken)
    assert script.main(["--tenant", "Demo Retail"]) == 1
    err = capsys.readouterr().err
    assert "database" in err.lower()
    assert "Traceback" not in err
