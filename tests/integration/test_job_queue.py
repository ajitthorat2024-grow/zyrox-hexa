"""The job queue on the real database (ADR-0004): atomic, safe with many workers, retried."""

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from apps.worker.runner import run
from tests.integration.helpers import Person
from zyrox.common.db import tenant_session
from zyrox.queue import Job, PermanentError, claim, enqueue, process, reap, run_once


@dataclass(frozen=True)
class Tenants:
    a: UUID
    b: UUID
    kind: str


@pytest.fixture
def tenants(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Tenants]:
    a, b = make_person(), make_person()
    yield Tenants(a.tenant_id, b.tenant_id, f"q-{uuid4().hex[:8]}")
    with owner_engine.begin() as c:
        for table in ("jobs", "channel_accounts"):
            c.execute(
                text(f"delete from {table} where tenant_id in (:a, :b)"),  # noqa: S608
                {"a": a.tenant_id, "b": b.tenant_id},
            )


def put(
    engine: Engine,
    tenant: UUID,
    kind: str,
    dedupe_key: str | None = None,
    delay: timedelta = timedelta(0),
) -> int | None:
    with tenant_session(engine, tenant) as session:
        return enqueue(
            session, kind, {"message_id": str(uuid4())}, dedupe_key=dedupe_key, delay=delay
        )


def row(owner_engine: Engine, job_id: int) -> dict[str, object]:
    with owner_engine.connect() as c:
        found = c.execute(text("select * from jobs where id = :i"), {"i": job_id}).mappings().one()
    return dict(found)


def ok(session: Session, job: Job) -> None:
    return None


def test_a_job_exists_only_if_the_transaction_commits(
    app_engine: Engine, owner_engine: Engine, tenants: Tenants
) -> None:
    with pytest.raises(RuntimeError), tenant_session(app_engine, tenants.a) as session:
        enqueue(session, tenants.kind)
        raise RuntimeError("the data write failed")
    with owner_engine.connect() as c:
        count = c.execute(
            text("select count(*) from jobs where kind = :k"), {"k": tenants.kind}
        ).scalar_one()
    assert count == 0


def test_queueing_the_same_job_twice_is_harmless(app_engine: Engine, tenants: Tenants) -> None:
    first = put(app_engine, tenants.a, tenants.kind, dedupe_key="m-1")
    assert first is not None
    assert put(app_engine, tenants.a, tenants.kind, dedupe_key="m-1") is None
    assert put(app_engine, tenants.a, tenants.kind, dedupe_key="m-2") is not None


def test_another_tenants_job_never_blocks_mine(app_engine: Engine, tenants: Tenants) -> None:
    assert put(app_engine, tenants.a, tenants.kind, dedupe_key="same") is not None
    assert put(app_engine, tenants.b, tenants.kind, dedupe_key="same") is not None


def test_a_finished_job_can_be_queued_again(app_engine: Engine, tenants: Tenants) -> None:
    put(app_engine, tenants.a, tenants.kind, dedupe_key="m-1")
    (job,) = claim(app_engine, tenants.kind)
    assert process(app_engine, job, {tenants.kind: ok}) == "done"
    assert put(app_engine, tenants.a, tenants.kind, dedupe_key="m-1") is not None


def test_a_job_that_is_not_due_yet_is_not_claimed(app_engine: Engine, tenants: Tenants) -> None:
    put(app_engine, tenants.a, tenants.kind, delay=timedelta(hours=1))
    assert claim(app_engine, tenants.kind) == []


def test_many_workers_never_take_the_same_job(app_engine: Engine, tenants: Tenants) -> None:
    for i in range(40):
        put(app_engine, tenants.a if i % 2 else tenants.b, tenants.kind)
    taken: list[list[int]] = []
    gate = threading.Barrier(6)

    def worker() -> None:
        gate.wait()
        got: list[int] = []
        while batch := claim(app_engine, tenants.kind, 5):
            got += [job.id for job in batch]
        taken.append(got)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    everything = [job_id for got in taken for job_id in got]
    assert len(everything) == 40
    assert len(set(everything)) == 40  # no job twice


def test_a_successful_job_is_done_and_its_work_is_kept(
    app_engine: Engine, owner_engine: Engine, tenants: Tenants
) -> None:
    job_id = put(app_engine, tenants.a, tenants.kind)

    def add_account(session: Session, job: Job) -> None:
        session.execute(
            text("insert into channel_accounts (tenant_id, type, address) values (:t, 'rest', :a)"),
            {"t": job.tenant_id, "a": f"{uuid4().hex}@example.test"},
        )

    (job,) = claim(app_engine, tenants.kind)
    assert process(app_engine, job, {tenants.kind: add_account}) == "done"
    assert row(owner_engine, job_id or 0)["status"] == "done"
    with owner_engine.connect() as c:
        accounts = c.execute(
            text("select count(*) from channel_accounts where tenant_id = :t"), {"t": tenants.a}
        ).scalar_one()
    assert accounts == 1


def test_a_failing_job_undoes_its_work_and_is_retried_later(
    app_engine: Engine, owner_engine: Engine, tenants: Tenants
) -> None:
    job_id = put(app_engine, tenants.a, tenants.kind)
    assert job_id is not None

    def half_done(session: Session, job: Job) -> None:
        session.execute(
            text(
                "insert into channel_accounts (tenant_id, type, address)"
                " values (:t, 'rest', 'x@e.test')"
            ),
            {"t": job.tenant_id},
        )
        raise RuntimeError("customer wrote: my card number is 4111")

    (job,) = claim(app_engine, tenants.kind)
    assert process(app_engine, job, {tenants.kind: half_done}) == "pending"
    after = row(owner_engine, job_id)
    assert after["attempts"] == 1
    assert after["last_error"] == "RuntimeError"  # the class only, never the message
    assert "4111" not in str(after)
    assert after["run_after"] > after["created_at"] + timedelta(seconds=20)  # type: ignore[operator]
    with owner_engine.connect() as c:
        left = c.execute(
            text("select count(*) from channel_accounts where tenant_id = :t"), {"t": tenants.a}
        ).scalar_one()
    assert left == 0  # the half-finished work was rolled back
    assert claim(app_engine, tenants.kind) == []  # and it waits for its back-off


def test_a_job_dies_after_its_last_attempt(
    app_engine: Engine, owner_engine: Engine, tenants: Tenants
) -> None:
    job_id = put(app_engine, tenants.a, tenants.kind)
    assert job_id is not None

    def broken(session: Session, job: Job) -> None:
        raise ValueError

    statuses = []
    for _ in range(5):
        with owner_engine.begin() as c:
            c.execute(text("update jobs set run_after = now() where id = :i"), {"i": job_id})
        (job,) = claim(app_engine, tenants.kind)
        statuses.append(process(app_engine, job, {tenants.kind: broken}))
    assert statuses == ["pending"] * 4 + ["dead"]
    assert row(owner_engine, job_id)["attempts"] == 5
    assert claim(app_engine, tenants.kind) == []


def test_a_permanent_error_skips_the_retries(
    app_engine: Engine, owner_engine: Engine, tenants: Tenants
) -> None:
    job_id = put(app_engine, tenants.a, tenants.kind)

    def hopeless(session: Session, job: Job) -> None:
        raise PermanentError

    (job,) = claim(app_engine, tenants.kind)
    assert process(app_engine, job, {tenants.kind: hopeless}) == "dead"
    assert row(owner_engine, job_id or 0)["attempts"] == 1


def test_a_kind_with_no_handler_is_dead_not_lost(
    app_engine: Engine, owner_engine: Engine, tenants: Tenants
) -> None:
    job_id = put(app_engine, tenants.a, tenants.kind)
    (job,) = claim(app_engine, tenants.kind)
    assert process(app_engine, job, {}) == "dead"
    assert row(owner_engine, job_id or 0)["last_error"] == "UnknownJobKind"


def test_a_slow_worker_cannot_finish_a_job_that_was_given_to_another(
    app_engine: Engine, owner_engine: Engine, tenants: Tenants
) -> None:
    job_id = put(app_engine, tenants.a, tenants.kind)
    assert job_id is not None
    (slow,) = claim(app_engine, tenants.kind)  # worker 1 takes it, then stalls
    with owner_engine.begin() as c:
        c.execute(
            text("update jobs set locked_at = now() - interval '1 hour' where id = :i"),
            {"i": job_id},
        )
    assert reap(app_engine, timedelta(minutes=5)) >= 1  # the reaper gives it back
    (fast,) = claim(app_engine, tenants.kind)  # worker 2 takes it
    assert fast.attempts == 2

    ran: list[str] = []

    def record(session: Session, job: Job) -> None:
        ran.append("ran")

    assert process(app_engine, slow, {tenants.kind: record}) is None  # worker 1 wakes up: refused
    assert row(owner_engine, job_id)["status"] == "running"  # worker 2 still owns it
    assert process(app_engine, fast, {tenants.kind: ok}) == "done"


def test_the_worker_loop_runs_queued_jobs_and_stops_when_asked(
    app_engine: Engine, tenants: Tenants
) -> None:
    seen: list[UUID] = []

    def note(session: Session, job: Job) -> None:
        seen.append(job.tenant_id)

    for tenant in (tenants.a, tenants.b):
        put(app_engine, tenant, tenants.kind)
    stop = threading.Event()
    thread = threading.Thread(target=run, args=(stop, app_engine, {tenants.kind: note}))
    thread.start()
    deadline = time.monotonic() + 20
    while len(seen) < 2 and time.monotonic() < deadline:
        time.sleep(0.1)
    stop.set()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert sorted(seen) == sorted([tenants.a, tenants.b])


def test_run_once_ignores_kinds_without_a_handler(app_engine: Engine, tenants: Tenants) -> None:
    put(app_engine, tenants.a, tenants.kind)
    assert run_once(app_engine, {"some-other-kind": ok}) == 0
    assert run_once(app_engine, {tenants.kind: ok}) == 1
