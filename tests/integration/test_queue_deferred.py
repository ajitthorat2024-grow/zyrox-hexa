"""ADR-0020: DeferredError puts a job back to pending, a fixed delay ahead, and never kills it."""

from collections.abc import Callable, Iterator
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from tests.integration.helpers import Person
from zyrox.common.db import tenant_session
from zyrox.queue import Job, claim, enqueue, process
from zyrox.queue.jobs import DeferredError


class Outage(Exception):
    """Stands in for LlmUnavailable: only its class name may be stored."""


@pytest.fixture
def tenant(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[tuple[UUID, str]]:
    person = make_person()
    kind = f"q-{uuid4().hex[:8]}"
    yield person.tenant_id, kind
    with owner_engine.begin() as c:
        c.execute(text("delete from jobs where tenant_id = :t"), {"t": person.tenant_id})


def park(session: Session, job: Job) -> None:
    try:
        raise Outage("customer wrote: card 4111")
    except Outage as cause:
        raise DeferredError(timedelta(hours=1)) from cause


def state(owner: Engine, job_id: int) -> tuple[str, int, str | None, float]:
    with owner.connect() as c:
        r = c.execute(
            text(
                "select status, attempts, last_error, extract(epoch from run_after - now())"
                " as ahead from jobs where id = :i"
            ),
            {"i": job_id},
        ).one()
    return r.status, r.attempts, r.last_error, float(r.ahead)


def test_a_deferred_job_goes_back_to_pending_one_delay_ahead_at_the_last_attempt(
    app_engine: Engine, owner_engine: Engine, tenant: tuple[UUID, str]
) -> None:
    tenant_id, kind = tenant
    with tenant_session(app_engine, tenant_id) as session:
        job_id = enqueue(session, kind, {"message_id": str(uuid4())})
    assert job_id is not None
    for _ in range(4):
        with owner_engine.begin() as c:
            c.execute(text("update jobs set run_after = now() where id = :i"), {"i": job_id})
        (job,) = claim(app_engine, kind)
        assert process(app_engine, job, {kind: park}) == "pending"
    with owner_engine.begin() as c:  # fifth claim: attempts == max_attempts, normally "dead"
        c.execute(text("update jobs set run_after = now() where id = :i"), {"i": job_id})
    (job,) = claim(app_engine, kind)
    assert job.attempts == job.max_attempts
    assert process(app_engine, job, {kind: park}) == "pending"
    status, attempts, error, ahead = state(owner_engine, job_id)
    assert (status, attempts) == ("pending", job.max_attempts - 1)
    assert error == "Outage"  # the cause's class name, never its message
    assert 59 * 60 <= ahead <= 61 * 60
    assert claim(app_engine, kind) == []  # it waits the hour


def test_a_deferred_job_is_not_counted_against_its_attempts_forever(
    app_engine: Engine, owner_engine: Engine, tenant: tuple[UUID, str]
) -> None:
    tenant_id, kind = tenant
    with tenant_session(app_engine, tenant_id) as session:
        job_id = enqueue(session, kind, {"message_id": str(uuid4())})
    assert job_id is not None
    for _ in range(12):
        with owner_engine.begin() as c:
            c.execute(text("update jobs set run_after = now() where id = :i"), {"i": job_id})
        (job,) = claim(app_engine, kind)
        assert process(app_engine, job, {kind: park}) == "pending"
    assert state(owner_engine, job_id)[0] == "pending"
