# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""M5.2c: what queues a `compose` job, the worker registration and `scripts/enqueue_compose.py`.

Interface assumed (plan, "Enqueue" and "Changes to existing files"):
- `customer_link` queues `compose` (payload ids only, dedupe key = message id) in its own
  transaction, only for an `owner_verified` match with intent REFUND_STATUS, ORDER_STATUS or
  DELIVERY_ISSUE.
- `scripts/enqueue_compose.py` has `main(argv)` with `--tenant NAME`; it queues `compose` for each
  verified, linked message with an in-scope intent that has no review item, prints counts only,
  returns 0, and 1 with "No such tenant." for an unknown tenant.
"""

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine

from tests.fakes.customer import FakeCustomerSystem, a_small_world
from tests.integration.compose_helpers import (
    SENTINEL_EMAIL,
    World,
    add_classification,
    add_mail,
    compose_jobs,
    make_world,  # noqa: F401  (fixture)
    review_items,
    run_compose,
    sentinel_system,
    world,  # noqa: F401  (fixture)
)
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.customer_job_helpers import enqueue_link, mail
from tests.integration.customer_job_helpers import handler_for as link_handler_for
from tests.integration.reclassify_helpers import rename_tenant
from tests.integration.test_classify import (
    api_uses_the_test_bucket,  # noqa: F401  (autouse fixture)
    feed_raw,
)
from tests.integration.test_classify_defer import claim_mine
from zyrox.common.storage import ObjectStore
from zyrox.customer.cache import TtlCache
from zyrox.queue import process

ASHA = "asha.rao@mail-1.example"
ORDER = [{"type": "order_id", "value": "ZR-2026-009001"}]


def link_mail(
    app_engine: Engine,
    owner: Engine,
    store: ObjectStore,
    w: World,
    *,
    sender: str,
    intent: str,
    topic: str = "Refunds",
    entities: list[dict[str, str]] | None = None,
) -> UUID:
    message = feed_raw(app_engine, store, w.account, mail(sender, "Please help me."))
    add_classification(owner, w.tenant, message, intent=intent, topic=topic, entities=entities)
    return message


def run_link(
    app_engine: Engine,
    owner: Engine,
    store: ObjectStore,
    w: World,
    message: UUID,
    system: FakeCustomerSystem,
) -> str | None:
    enqueue_link(owner, w.tenant, message)
    job = claim_mine(owner, w.tenant, "customer_link")
    handler = link_handler_for(app_engine, store, system, TtlCache())
    return process(app_engine, job, {"customer_link": handler})


# ---- 17. customer_link queues compose only for a verified in-scope mail ------------------------


@pytest.mark.parametrize(
    ("intent", "topic"),
    [
        ("REFUND_STATUS", "Refunds"),
        ("ORDER_STATUS", "Orders"),
        ("DELIVERY_ISSUE", "Delivery"),
    ],
)
def test_a_verified_mail_with_an_in_scope_intent_queues_one_compose_job(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    world: World,
    intent: str,
    topic: str,
) -> None:
    message = link_mail(
        app_engine, owner_engine, store, world, sender=ASHA, intent=intent, topic=topic
    )
    assert run_link(app_engine, owner_engine, store, world, message, a_small_world()) == "done"
    (job,) = compose_jobs(owner_engine, world.tenant)
    assert job.payload == {"message_id": str(message)}  # ids only
    assert job.dedupe_key == str(message)
    assert job.status == "pending"


@pytest.mark.parametrize("intent", ["REFUND_REQUEST", "GENERAL_QUESTION", "COMPLAINT"])
def test_a_verified_mail_with_another_intent_queues_nothing(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World, intent: str
) -> None:
    message = link_mail(app_engine, owner_engine, store, world, sender=ASHA, intent=intent)
    run_link(app_engine, owner_engine, store, world, message, a_small_world())
    assert compose_jobs(owner_engine, world.tenant) == []


def test_an_unverified_match_by_order_id_queues_nothing(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    message = link_mail(
        app_engine,
        owner_engine,
        store,
        world,
        sender="stranger@mail-9.example",
        intent="REFUND_STATUS",
        entities=ORDER,
    )
    run_link(app_engine, owner_engine, store, world, message, a_small_world())
    assert compose_jobs(owner_engine, world.tenant) == []
    assert review_items(owner_engine, world.tenant) == []


def test_a_sender_with_no_match_queues_nothing(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    message = link_mail(
        app_engine,
        owner_engine,
        store,
        world,
        sender="nobody@mail-9.example",
        intent="REFUND_STATUS",
    )
    run_link(app_engine, owner_engine, store, world, message, a_small_world())
    assert compose_jobs(owner_engine, world.tenant) == []


def test_running_customer_link_again_does_not_queue_a_second_compose_job(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    message = link_mail(app_engine, owner_engine, store, world, sender=ASHA, intent="REFUND_STATUS")
    system = a_small_world()
    run_link(app_engine, owner_engine, store, world, message, system)
    run_link(app_engine, owner_engine, store, world, message, system)
    assert len(compose_jobs(owner_engine, world.tenant)) == 1


def test_the_compose_job_is_queued_in_the_same_transaction_as_the_link(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    """A customer system that is down stores no link and queues no compose job."""
    import psycopg

    message = link_mail(app_engine, owner_engine, store, world, sender=ASHA, intent="REFUND_STATUS")
    system = a_small_world()
    system.error = psycopg.OperationalError("connection refused")
    assert run_link(app_engine, owner_engine, store, world, message, system) == "pending"
    assert compose_jobs(owner_engine, world.tenant) == []


# ---- 4. worker registration --------------------------------------------------------------------


def test_the_worker_registers_the_compose_handler(app_engine: Engine, store: ObjectStore) -> None:
    from apps.worker.handlers import build_handlers

    assert "compose" in build_handlers(app_engine, store)


# ---- 5. scripts/enqueue_compose.py -------------------------------------------------------------


def named(owner: Engine, w: World) -> str:
    return rename_tenant(owner, w.tenant)


def mail_for_script(owner: Engine, w: World, **kwargs: Any) -> UUID:
    return add_mail(owner, w, **kwargs)


def test_the_script_queues_compose_for_linked_verified_in_scope_mail(
    owner_engine: Engine, world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.enqueue_compose import main

    name = named(owner_engine, world)
    wanted = [
        mail_for_script(owner_engine, world),
        mail_for_script(owner_engine, world, topic="Orders", intent="ORDER_STATUS"),
        mail_for_script(owner_engine, world, topic="Delivery", intent="DELIVERY_ISSUE"),
    ]
    mail_for_script(owner_engine, world, intent="GENERAL_QUESTION", topic="Other")
    mail_for_script(owner_engine, world, link=("order_id", "C91001", False))
    mail_for_script(owner_engine, world, link=("none", None, False))
    mail_for_script(owner_engine, world, link=None)
    mail_for_script(owner_engine, world, classify=False)
    assert main(["--tenant", name]) == 0
    jobs = compose_jobs(owner_engine, world.tenant)
    assert sorted(j.payload["message_id"] for j in jobs) == sorted(str(m) for m in wanted)
    assert all(j.dedupe_key == j.payload["message_id"] for j in jobs)
    out = capsys.readouterr().out
    assert "3" in out
    assert SENTINEL_EMAIL not in out


def test_the_script_is_idempotent(owner_engine: Engine, world: World) -> None:
    from scripts.enqueue_compose import main

    name = named(owner_engine, world)
    mail_for_script(owner_engine, world)
    assert main(["--tenant", name]) == 0
    assert main(["--tenant", name]) == 0
    assert len(compose_jobs(owner_engine, world.tenant)) == 1


def test_the_script_skips_mail_that_already_has_a_review_item(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    from scripts.enqueue_compose import main

    name = named(owner_engine, world)
    done = mail_for_script(owner_engine, world)
    run_compose(app_engine, owner_engine, world, done, sentinel_system())
    fresh = mail_for_script(owner_engine, world)
    assert main(["--tenant", name]) == 0
    pending = [j for j in compose_jobs(owner_engine, world.tenant) if j.status == "pending"]
    assert [j.payload["message_id"] for j in pending] == [str(fresh)]


def test_the_script_does_not_touch_another_tenants_mail(
    make_world: Any, owner_engine: Engine
) -> None:
    from scripts.enqueue_compose import main

    one, two = make_world(), make_world()
    name = named(owner_engine, one)
    named(owner_engine, two)
    mail_for_script(owner_engine, one)
    mail_for_script(owner_engine, two)
    assert main(["--tenant", name]) == 0
    assert len(compose_jobs(owner_engine, one.tenant)) == 1
    assert compose_jobs(owner_engine, two.tenant) == []


def test_the_script_refuses_an_unknown_tenant(
    owner_engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.enqueue_compose import main

    assert main(["--tenant", "No Such Tenant Anywhere"]) == 1
    assert "No such tenant." in capsys.readouterr().err
