"""The retention purge (ADR-0010).

Rules, per tenant:
- Raw mail, its text document and its row go after `tenant_settings.retention_days` (default 90).
- Spam goes after 30 days, unless a person released it: then the normal rule counts from the
  release date (ADR-0004).
- Audit events are never touched.

Order for each batch: pick the rows (one short transaction), delete the S3 objects (no transaction
open), then delete the rows and write the audit event. A failure in S3 leaves the row in place, so
the next run finds it again. Nothing here reads or logs mail text: only ids and counts.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from zyrox.common.audit import record_system_event
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.queue import Handler, Job, enqueue

log = logging.getLogger("zyrox.retention")

KIND = "retention_purge"
SPAM_DAYS = 30
BATCH = 200
MAX_BATCHES_PER_RUN = 50  # 10,000 messages per tenant per run; the rest waits for tomorrow
RUN_AFTER_HOUR_UTC = 2  # once a day, after 02:00 UTC


class PurgeIncomplete(Exception):
    """Some objects could not be deleted. The job is retried; those rows are still there."""


@dataclass
class PurgeResult:
    messages: int = 0
    spam: int = 0
    raw_objects: int = 0
    text_objects: int = 0
    failed: int = 0
    more: bool = False


_PICK = text(
    """
    select m.id, m.raw_ref, m.text_ref, (m.state = 'spam' and v.released_at is null) as is_spam
    from inbound_messages m
    left join spam_verdicts v on v.inbound_message_id = m.id
    where case
            when m.state = 'spam' and v.released_at is null then m.received_at < :spam_cutoff
            else coalesce(v.released_at, m.received_at) < :cutoff
          end
    order by m.received_at
    limit :batch
    """
)

# A raw object is content-addressed, so another row can share it. Only unshared ones are deleted.
_UNSHARED_RAW = text(
    """
    select distinct b.raw_ref from inbound_messages b
    where b.id = any(:ids)
      and not exists (
        select 1 from inbound_messages o where o.raw_ref = b.raw_ref and o.id <> all(:ids)
      )
    """
)


def purge_tenant(
    engine: Engine,
    store: ObjectStore,
    tenant_id: UUID,
    retention_days: int,
    *,
    now: datetime | None = None,
    batch: int = BATCH,
    max_batches: int = MAX_BATCHES_PER_RUN,
) -> PurgeResult:
    """One purge run for one tenant. Writes one audit event, even when nothing was old enough."""
    moment = now or datetime.now(UTC)
    days = max(retention_days, 1)
    cutoff = moment - timedelta(days=days)
    spam_cutoff = moment - timedelta(days=min(SPAM_DAYS, days))
    result = PurgeResult()
    skipped: set[UUID] = set()

    for _ in range(max_batches):
        with tenant_session(engine, tenant_id) as session:
            rows = session.execute(
                _PICK, {"cutoff": cutoff, "spam_cutoff": spam_cutoff, "batch": batch + len(skipped)}
            ).all()
            rows = [r for r in rows if r.id not in skipped][:batch]
            if not rows:
                break
            ids = [r.id for r in rows]
            shared_free = set(session.execute(_UNSHARED_RAW, {"ids": ids}).scalars().all())

        deleted: list[UUID] = []
        for row in rows:
            try:
                if row.raw_ref in shared_free:
                    store.delete(row.raw_ref)
                    result.raw_objects += 1
                if row.text_ref:
                    store.delete(row.text_ref)
                    result.text_objects += 1
            except (ClientError, BotoCoreError):
                result.failed += 1
                skipped.add(row.id)
                continue
            deleted.append(row.id)
            if row.is_spam:
                result.spam += 1

        if deleted:
            with tenant_session(engine, tenant_id) as session:
                session.execute(
                    text("delete from inbound_messages where id = any(:ids)"), {"ids": deleted}
                )
            result.messages += len(deleted)
        if len(rows) < batch:
            break
    else:
        result.more = True

    with tenant_session(engine, tenant_id) as session:  # model-call traces follow the same window
        session.execute(text("delete from llm_calls where created_at < :c"), {"c": cutoff})
    _audit(engine, tenant_id, days, result)
    log.info(
        "retention_run tenant=%s messages=%d spam=%d failed=%d more=%s",
        tenant_id,
        result.messages,
        result.spam,
        result.failed,
        result.more,
    )
    return result


def _audit(engine: Engine, tenant_id: UUID, days: int, result: PurgeResult) -> None:
    with tenant_session(engine, tenant_id) as session:
        record_system_event(
            session,
            tenant_id,
            "retention.purge",
            "partial" if result.failed else "ok",
            "tenant",
            str(tenant_id),
            {
                "retention_days": days,
                "spam_days": min(SPAM_DAYS, days),
                "messages_deleted": result.messages,
                "spam_deleted": result.spam,
                "raw_objects_deleted": result.raw_objects,
                "text_objects_deleted": result.text_objects,
                "failed": result.failed,
                "more_waiting": result.more,
            },
        )


def make_handler(engine: Engine, store: ObjectStore) -> Handler:
    def handle(_session: Session, job: Job) -> None:
        days = int(job.payload["retention_days"])
        result = purge_tenant(engine, store, job.tenant_id, days)
        if result.failed:
            raise PurgeIncomplete(f"{result.failed} messages could not be fully deleted")

    return handle


def schedule_purges(engine: Engine, now: datetime | None = None) -> int:
    """Queue today's purge for each tenant, once. Called every minute; cheap when already done."""
    moment = now or datetime.now(UTC)
    if moment.hour < RUN_AFTER_HOUR_UTC:
        return 0
    day = moment.strftime("%Y-%m-%d")
    with engine.connect() as connection:
        tenants = connection.execute(
            text("select tenant_id, retention_days from retention_tenants()")
        ).all()
    queued = 0
    for row in tenants:
        with tenant_session(engine, row.tenant_id) as session:
            already = session.execute(
                text("select 1 from jobs where kind = :k and dedupe_key = :d limit 1"),
                {"k": KIND, "d": day},
            ).first()
            if already is None and enqueue(
                session, KIND, {"retention_days": row.retention_days}, dedupe_key=day
            ):
                queued += 1
    return queued
