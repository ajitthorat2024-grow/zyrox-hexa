"""The Postgres job queue (Developer Guide 9.3, ADR-0004).

A job is created in the same transaction as the data it works on, so one never exists without the
other. Workers claim jobs with FOR UPDATE SKIP LOCKED (through `jobs_claim`, because the worker
does not know the tenant yet) and then do everything else inside that job's own tenant session,
so Row-Level Security applies to handlers like it does to requests.

Rules for handlers: be idempotent (running twice equals running once), keep `payload` to ids
(never email text), and never call an outside service inside the transaction you are handed.
"""

import json
import logging
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, Engine, text
from sqlalchemy.orm import Session

from zyrox.common.db import tenant_session

log = logging.getLogger("zyrox.queue")

# A job still `running` after this long belongs to a worker that died.
REAP_AFTER = timedelta(minutes=5)
BACKOFF_BASE_SECONDS = 30.0
BACKOFF_CAP_SECONDS = 3600.0

_rng = random.SystemRandom()


class PermanentError(Exception):
    """Raise from a handler when retrying cannot help: the job goes straight to `dead`."""


class DeferredError(Exception):
    """Raise from a handler to try again after `delay`, however many attempts were used (ADR-0020).

    Raise it `from` the real cause: the cause's class name becomes the job's `last_error`.
    """

    def __init__(self, delay: timedelta) -> None:
        super().__init__("deferred")
        self.delay = delay


class UnknownJobKind(PermanentError):
    """No handler is registered for this kind of job."""


@dataclass(frozen=True)
class Job:
    id: int
    tenant_id: UUID
    kind: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


Handler = Callable[[Session, Job], None]


class _Superseded(Exception):
    """This run no longer owns the job (it was reaped and claimed again)."""


def backoff_seconds(attempts: int, jitter: float | None = None) -> float:
    """Wait before retry number `attempts`: 30 s, 60 s, 120 s ... up to an hour, +/-20 %."""
    base = min(BACKOFF_BASE_SECONDS * 2 ** max(attempts - 1, 0), BACKOFF_CAP_SECONDS)
    return float(base * (_rng.uniform(0.8, 1.2) if jitter is None else jitter))


def enqueue(
    session: Session,
    kind: str,
    payload: Mapping[str, Any] | None = None,
    *,
    dedupe_key: str | None = None,
    priority: int = 0,
    delay: timedelta = timedelta(0),
) -> int | None:
    """Queue a job for the session's tenant, in the session's transaction.

    Returns the job id, or None when an identical job (same tenant, kind and `dedupe_key`) is
    already waiting or running: queueing twice is harmless.
    """
    job_id = session.execute(
        text(
            "insert into jobs (tenant_id, kind, payload, dedupe_key, priority, run_after)"
            " values (nullif(current_setting('app.tenant_id', true), '')::uuid, :kind,"
            " cast(:payload as jsonb), :dedupe, :priority, now() + make_interval(secs => :delay))"
            " on conflict (tenant_id, kind, dedupe_key)"
            " where dedupe_key is not null and status in ('pending', 'running')"
            " do nothing returning id"
        ),
        {
            "kind": kind,
            "payload": json.dumps(payload or {}),
            "dedupe": dedupe_key,
            "priority": priority,
            "delay": delay.total_seconds(),
        },
    ).scalar_one_or_none()
    return None if job_id is None else int(job_id)


def claim(engine: Engine, kind: str, limit: int = 10) -> list[Job]:
    """Take up to `limit` waiting jobs of one kind. Two workers never get the same job."""
    with engine.begin() as connection:
        rows = connection.execute(
            text(
                "select id, tenant_id, kind, payload, attempts, max_attempts"
                " from jobs_claim(:kind, :limit)"
            ),
            {"kind": kind, "limit": limit},
        ).all()
    return [
        Job(r.id, r.tenant_id, r.kind, dict(r.payload), r.attempts, r.max_attempts) for r in rows
    ]


def _finish(session: Session, job: Job) -> bool:
    result = cast(
        CursorResult[object],
        session.execute(
            text(
                "update jobs set status = 'done', locked_at = null, finished_at = now()"
                " where id = :id and status = 'running' and attempts = :attempts"
            ),
            {"id": job.id, "attempts": job.attempts},
        ),
    )
    return result.rowcount == 1


def fail(engine: Engine, job: Job, error: BaseException) -> str | None:
    """Record a failed run: retry later with back-off, or `dead` when it cannot or may not retry.

    A `DeferredError` is never dead: the job waits `delay` and keeps one attempt in hand.
    Only the error's class name is stored: its message could contain email text.
    Returns the job's new status, or None if this run no longer owned the job.
    """
    deferred = isinstance(error, DeferredError)
    dead = not deferred and (isinstance(error, PermanentError) or job.attempts >= job.max_attempts)
    named = error.__cause__ if isinstance(error, DeferredError) and error.__cause__ else error
    delay = error.delay.total_seconds() if isinstance(error, DeferredError) else None
    with tenant_session(engine, job.tenant_id) as session:
        status = session.execute(
            text(
                "update jobs set status = case when :dead then 'dead' else 'pending' end,"
                " locked_at = null, last_error = :error,"
                " run_after = now() + make_interval(secs => :delay),"
                " attempts = case when :deferred then greatest(max_attempts - 1, 0)"
                " else attempts end,"
                " finished_at = case when :dead then now() end"
                " where id = :id and status = 'running' and attempts = :attempts"
                " returning status"
            ),
            {
                "dead": dead,
                "deferred": deferred,
                "error": type(named).__name__,
                "delay": backoff_seconds(job.attempts) if delay is None else delay,
                "id": job.id,
                "attempts": job.attempts,
            },
        ).scalar_one_or_none()
    return None if status is None else str(status)


def process(engine: Engine, job: Job, handlers: Mapping[str, Handler]) -> str | None:
    """Run one claimed job. Its work and its `done` mark commit together, or neither does.

    Returns the job's final status for this run ('done', 'pending' for a retry, 'dead'), or None
    if the job was taken over by another worker meanwhile (this run's work is rolled back).
    """
    handler = handlers.get(job.kind)
    if handler is None:
        return fail(engine, job, UnknownJobKind(job.kind))
    try:
        with tenant_session(engine, job.tenant_id) as session:
            handler(session, job)
            if not _finish(session, job):
                raise _Superseded
    except _Superseded:
        log.warning("job_superseded id=%s kind=%s", job.id, job.kind)
        return None
    except Exception as error:
        status = fail(engine, job, error)
        log.warning(
            "job_failed id=%s kind=%s error=%s -> %s",
            job.id,
            job.kind,
            type(error).__name__,
            status,
        )
        return status
    return "done"


def run_once(engine: Engine, handlers: Mapping[str, Handler], limit: int = 10) -> int:
    """Claim and run waiting jobs of every kind that has a handler. Returns how many ran."""
    ran = 0
    for kind in handlers:
        for job in claim(engine, kind, limit):
            process(engine, job, handlers)
            ran += 1
    return ran


def reap(engine: Engine, timeout: timedelta = REAP_AFTER) -> int:
    """Put jobs of dead workers back in the queue (or `dead` after the last attempt)."""
    with engine.begin() as connection:
        count = connection.execute(
            text("select jobs_reap(make_interval(secs => :seconds))"),
            {"seconds": timeout.total_seconds()},
        ).scalar_one()
    return int(count)
