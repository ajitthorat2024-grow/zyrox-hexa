"""Queue a classify job again for mail the AI never answered.

Two kinds of message are picked up, both only when `ready`, with no live classify job and no
human label (synthetic labels do not protect a message):
- model unavailable: its stored answer says the model could not be reached (flag or reason);
  the old answer is removed so the worker writes a real one;
- never classified: no answer at all (for example its job died).

Everything runs in the caller's tenant session, so it is one transaction and RLS keeps it inside
one tenant. Counts only; no message text.
"""

from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

UNREACHABLE_REASON = "The AI model could not be reached"

_UNREACHABLE_SQL = text(
    "select m.id from inbound_messages m where m.state = 'ready'"
    " and exists (select 1 from classifications c where c.inbound_message_id = m.id"
    " and (c.flags @> cast('[\"model_unavailable\"]' as jsonb) or c.reason = :reason))"
    " and not exists (select 1 from corrections k where k.inbound_message_id = m.id"
    " and k.source not in ('synthetic', 'synthetic_eval'))"
    " and not exists (select 1 from jobs j where j.kind = 'classify'"
    " and j.payload->>'message_id' = cast(m.id as text) and j.status in ('pending', 'running'))"
    " order by m.id"
)
_NEVER_SQL = text(
    "select m.id from inbound_messages m where m.state = 'ready'"
    " and not exists (select 1 from classifications c where c.inbound_message_id = m.id)"
    " and not exists (select 1 from corrections k where k.inbound_message_id = m.id"
    " and k.source not in ('synthetic', 'synthetic_eval'))"
    " and not exists (select 1 from jobs j where j.kind = 'classify'"
    " and j.payload->>'message_id' = cast(m.id as text) and j.status in ('pending', 'running'))"
    " order by m.id"
)
_WRONG_SQL = text(
    "select m.id from inbound_messages m"
    " join classifications c on c.inbound_message_id = m.id and c.method = 'llm'"
    " join lateral (select k.new_value from corrections k where k.inbound_message_id = m.id"
    " and k.field = 'topic' and k.source in ('synthetic', 'synthetic_eval')"
    " order by k.created_at desc limit 1) lab on true"
    " where m.state = 'ready' and c.topic <> lab.new_value"
    " and not exists (select 1 from corrections k where k.inbound_message_id = m.id"
    " and k.source not in ('synthetic', 'synthetic_eval'))"
    " and not exists (select 1 from jobs j where j.kind = 'classify'"
    " and j.payload->>'message_id' = cast(m.id as text) and j.status in ('pending', 'running'))"
    " order by m.id"
)
_DELETE_SQL = text("delete from classifications where inbound_message_id = :m")
_INSERT_SQL = text(
    "insert into jobs (tenant_id, kind, payload, dedupe_key) values"
    " (:t, 'classify', jsonb_build_object('message_id', cast(:m as text)), :m)"
    " on conflict do nothing returning id"
)


@dataclass(frozen=True)
class Unreachable:
    model_unavailable: list[UUID] = field(default_factory=list)
    never_classified: list[UUID] = field(default_factory=list)


@dataclass(frozen=True)
class Requeued:
    model_unavailable: int
    never_classified: int


def find_unreachable(session: Session) -> Unreachable:
    """Message ids the AI never answered, in the session's tenant. Writes nothing."""
    unavailable = list(session.execute(_UNREACHABLE_SQL, {"reason": UNREACHABLE_REASON}).scalars())
    never = list(session.execute(_NEVER_SQL).scalars())
    return Unreachable(unavailable, never)


def requeue(session: Session, tenant_id: UUID, *, dry_run: bool = False) -> Requeued:
    """Queue a classify job for each unreachable message, in the caller's transaction."""
    found = find_unreachable(session)
    if dry_run:
        return Requeued(len(found.model_unavailable), len(found.never_classified))
    unavailable = 0
    for message in found.model_unavailable:
        session.execute(_DELETE_SQL, {"m": message})
        unavailable += _queue(session, tenant_id, message)
    never = sum(_queue(session, tenant_id, message) for message in found.never_classified)
    return Requeued(unavailable, never)


@dataclass(frozen=True)
class Wrong:
    wrong: list[UUID] = field(default_factory=list)


@dataclass(frozen=True)
class RequeuedWrong:
    queued: int


def find_wrong(session: Session) -> Wrong:
    """Ready mail the LLM tier classified differently from its newest synthetic topic label."""
    return Wrong(list(session.execute(_WRONG_SQL).scalars()))


def requeue_wrong(session: Session, tenant_id: UUID, *, dry_run: bool = False) -> RequeuedWrong:
    """Delete the old answer and queue one classify job per wrong message, in one transaction."""
    found = find_wrong(session).wrong
    if dry_run:
        return RequeuedWrong(len(found))
    queued = 0
    for message in found:
        session.execute(_DELETE_SQL, {"m": message})
        queued += _queue(session, tenant_id, message)
    return RequeuedWrong(queued)


def _queue(session: Session, tenant_id: UUID, message: UUID) -> int:
    row = session.execute(_INSERT_SQL, {"t": tenant_id, "m": str(message)}).first()
    return 0 if row is None else 1
