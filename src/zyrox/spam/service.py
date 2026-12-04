"""The spam check job and the actions a person takes on its verdicts (ADR-0007).

A message that is SPAM or AUTOMATED gets state `spam` and no `classify` job: no AI step ever runs
on it. Everything else becomes `ready` and is queued for classification. Nothing is deleted here;
the retention job removes spam after 30 days.
"""

import json
import logging
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from zyrox.auth.service import audit
from zyrox.common.storage import ObjectStore
from zyrox.queue import Handler, Job, PermanentError, enqueue
from zyrox.spam.filters import decide

log = logging.getLogger("zyrox.spam")

STOPPED = ("spam", "automated")


def make_handler(store: ObjectStore) -> Handler:
    def handle(session: Session, job: Job) -> None:
        message_id = UUID(str(job.payload["message_id"]))
        row = session.execute(
            text(
                "select state, from_addr, text_ref, auth_results from inbound_messages"
                " where id = :id"
            ),
            {"id": message_id},
        ).one_or_none()
        if row is None:
            raise PermanentError("the message no longer exists")
        if row.state != "preprocessed":
            return  # already checked: running twice changes nothing
        signals: dict[str, Any] = {}
        if row.text_ref:
            signals = json.loads(store.get(row.text_ref)).get("signals", {})
        patterns = list(
            session.execute(text("select pattern from sender_blocklist")).scalars().all()
        )
        decision = decide(row.from_addr, signals, row.auth_results or {}, patterns)
        if decision.verdict != "clean":
            session.execute(
                text(
                    "insert into spam_verdicts (tenant_id, inbound_message_id, verdict, reason,"
                    " score, filters) values (nullif(current_setting('app.tenant_id', true), '')"
                    "::uuid, :m, :v, :r, :s, cast(:f as jsonb)) on conflict do nothing"
                ),
                {
                    "m": message_id,
                    "v": decision.verdict,
                    "r": decision.reason,
                    "s": decision.score,
                    "f": json.dumps(decision.filters),
                },
            )
        stopped = decision.verdict in STOPPED
        session.execute(
            text(
                "update inbound_messages set state = :state, updated_at = now()"
                " where id = :id and state = 'preprocessed'"
            ),
            {"state": "spam" if stopped else "ready", "id": message_id},
        )
        if not stopped:
            enqueue(
                session, "classify", {"message_id": str(message_id)}, dedupe_key=str(message_id)
            )
        log.info("spam_checked id=%s verdict=%s", message_id, decision.verdict)

    return handle


@dataclass(frozen=True)
class SpamRow:
    id: int
    from_email: str
    subject: str
    reason: str
    score: float | None
    received_at: Any
    trace_id: str


def list_spam(
    session: Session, reason: str | None, limit: int, before: int | None
) -> list[SpamRow]:
    rows = session.execute(
        text(
            "select v.id, m.from_addr, m.subject, v.reason, v.score, m.received_at, m.trace_id"
            " from spam_verdicts v join inbound_messages m on m.id = v.inbound_message_id"
            " where v.verdict in ('spam', 'automated') and v.released_at is null"
            " and (cast(:reason as text) is null or v.reason = :reason)"
            " and (cast(:before as bigint) is null or v.id < :before)"
            " order by v.id desc limit :limit"
        ),
        {"reason": reason, "before": before, "limit": limit},
    ).all()
    return [
        SpamRow(
            r.id,
            r.from_addr,
            r.subject,
            r.reason,
            None if r.score is None else float(r.score),
            r.received_at,
            r.trace_id,
        )
        for r in rows
    ]


def stats(session: Session) -> tuple[int, int, int]:
    row = session.execute(
        text(
            "select"
            " count(*) filter (where verdict in ('spam','automated') and released_at is null"
            "   and created_at >= date_trunc('day', now())),"
            " count(*) filter (where released_at >= now() - interval '7 days'),"
            " count(*) filter (where reason = 'virus' and created_at >= date_trunc('day', now()))"
            " from spam_verdicts"
        )
    ).one()
    return int(row[0]), int(row[1]), int(row[2])


Outcome = Literal["released", "already", "virus", "missing"]


def release(session: Session, verdict_id: int, tenant_id: UUID, user_id: UUID) -> Outcome:
    """Put a stopped message back in the pipeline. Re-queues exactly once: the update only
    matches while the verdict is unreleased, so a second click finds nothing to do."""
    found = session.execute(
        text("select reason, released_at, inbound_message_id from spam_verdicts where id = :id"),
        {"id": verdict_id},
    ).one_or_none()
    if found is None:
        return "missing"
    if found.reason == "virus":
        return "virus"
    if found.released_at is not None:
        return "already"
    claimed = session.execute(
        text(
            "update spam_verdicts set released_by = :u, released_at = now()"
            " where id = :id and released_at is null returning inbound_message_id"
        ),
        {"u": user_id, "id": verdict_id},
    ).scalar_one_or_none()
    if claimed is None:
        return "already"
    session.execute(
        text("update inbound_messages set state = 'ready', updated_at = now() where id = :m"),
        {"m": claimed},
    )
    enqueue(session, "classify", {"message_id": str(claimed)}, dedupe_key=str(claimed))
    audit(session, tenant_id, "spam.release", "ok", user_id, {"verdict_id": verdict_id})
    return "released"


def block_sender(
    session: Session,
    verdict_id: int,
    scope: Literal["address", "domain"],
    tenant_id: UUID,
    user_id: UUID,
) -> str | None:
    """Add the sender (or their whole domain) to the tenant block list. Returns the pattern."""
    sender = session.execute(
        text(
            "select m.from_addr from spam_verdicts v"
            " join inbound_messages m on m.id = v.inbound_message_id where v.id = :id"
        ),
        {"id": verdict_id},
    ).scalar_one_or_none()
    if sender is None:
        return None
    address = str(sender).strip().lower()
    pattern = address if scope == "address" else "@" + address.rpartition("@")[2]
    session.execute(
        text(
            "insert into sender_blocklist (tenant_id, pattern, created_by) values"
            " (nullif(current_setting('app.tenant_id', true), '')::uuid, :p, :u)"
            " on conflict (tenant_id, pattern) do nothing"
        ),
        {"p": pattern, "u": user_id},
    )
    audit(session, tenant_id, "spam.block_sender", "ok", user_id, {"scope": scope})
    return pattern
