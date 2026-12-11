"""M4.4c: a retrain job trains its own tenant only; queued jobs are tenant-private.

The job under test is inserted as `running`, so the dev worker cannot claim it.
"""

import json
from collections.abc import Callable, Iterator
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_helpers import add_account, add_message, models, seed, user_of
from tests.integration.helpers import Person
from zyrox.classify import fast
from zyrox.classify.corrections import correct
from zyrox.common.db import tenant_session
from zyrox.queue import Job, process

KIND = "train_fast_tier"
CLEAN = {"Delivery": 20, "Billing": 20, "Returns": 10}


@pytest.fixture
def two(
    make_person: Callable[..., Person],  # noqa: F811 (fixture used as a parameter)
    owner_engine: Engine,
) -> Iterator[tuple[UUID, UUID]]:
    one, other = make_person(role="admin"), make_person(role="admin")
    yield one.tenant_id, other.tenant_id
    with owner_engine.begin() as c:
        for tenant in (one.tenant_id, other.tenant_id):
            for table in (
                "jobs",
                "fast_models",
                "email_embeddings",
                "corrections",
                "classifications",
                "inbound_messages",
                "channel_accounts",
            ):
                c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": tenant})  # noqa: S608


def test_a_job_queued_in_tenant_a_trains_tenant_a_and_leaves_tenant_b_without_a_model(
    app_engine: Engine, owner_engine: Engine, two: tuple[UUID, UUID]
) -> None:
    a, b = two
    seed(owner_engine, a, CLEAN)
    seed(owner_engine, b, CLEAN)  # tenant B has plenty of labels, but no job
    with owner_engine.begin() as c:
        job_id = c.execute(
            text(
                "insert into jobs (tenant_id, kind, payload, status, attempts, locked_at)"
                " values (:t, :k, cast(:p as jsonb), 'running', 1, now()) returning id"
            ),
            {"t": a, "k": KIND, "p": json.dumps({"mailbox_type": "company"})},
        ).scalar_one()
    job = Job(int(job_id), a, KIND, {"mailbox_type": "company"}, 1, 5)
    assert process(app_engine, job, {KIND: fast.make_handler(app_engine)}) == "done"
    assert [m.version for m in models(owner_engine, a)] == [1]  # type: ignore[attr-defined]  # row
    assert models(owner_engine, b) == []


def test_a_correction_queues_its_job_for_its_own_tenant_and_the_other_tenant_cannot_see_it(
    app_engine: Engine, owner_engine: Engine, two: tuple[UUID, UUID]
) -> None:
    a, b = two
    message = add_message(owner_engine, a, add_account(owner_engine, a))
    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                " confidence, method, action_level) values (:t, :m, 'Delivery',"
                " 'DELIVERY_ISSUE', 0.9, 'llm', 'info_only')"
            ),
            {"t": a, "m": message},
        )
    with tenant_session(app_engine, a) as session:
        outcome = correct(session, a, user_of(owner_engine, a), message, "topic", "Billing", "why")
    assert outcome == "ok"
    with owner_engine.connect() as c:
        owners = (
            c.execute(
                text("select tenant_id from jobs where kind = :k and tenant_id in (:a, :b)"),
                {"k": KIND, "a": a, "b": b},
            )
            .scalars()
            .all()
        )
    assert owners == [a]
    with tenant_session(app_engine, b) as session:
        seen = session.execute(
            text("select count(*) from jobs where kind = :k"), {"k": KIND}
        ).scalar_one()
    assert seen == 0
