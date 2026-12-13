"""Run the spam content rules again on mail already in the system (ADR-0021 point 9).

Eligible: state `ready`, stored text, no spam verdict at all (so a released mail, which keeps its
verdict, is never stopped twice) and no human label (synthetic labels do not protect a message).
A stopped mail gets its verdict, state `spam`, and loses its pending classify job; the old
classification stays. All in the caller's tenant session: one transaction, RLS keeps it inside one
tenant. Counts only; no message text is logged.
"""

import json
import logging
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from zyrox.common.storage import ObjectStore
from zyrox.spam.filters import content_rules
from zyrox.spam.policy import load_policy
from zyrox.spam.service import insert_verdict

log = logging.getLogger("zyrox.spam")

_ELIGIBLE = text(
    "select m.id, m.subject, m.text_ref from inbound_messages m"
    " where m.state = 'ready' and m.text_ref is not null"
    " and not exists (select 1 from spam_verdicts v where v.inbound_message_id = m.id)"
    " and not exists (select 1 from corrections k where k.inbound_message_id = m.id"
    " and k.source not in ('synthetic', 'synthetic_eval'))"
    " order by m.id"
)
_MOVE = text(
    "update inbound_messages set state = 'spam', updated_at = now()"
    " where id = :m and state = 'ready' returning id"
)
_DROP_JOB = text(
    "delete from jobs where kind = 'classify' and status = 'pending'"
    " and payload->>'message_id' = cast(:m as text)"
)


@dataclass(frozen=True)
class Respammed:
    moved: int


def respam(
    session: Session, store: ObjectStore, tenant_id: UUID, *, dry_run: bool = False
) -> Respammed:
    policy = load_policy()
    moved = 0
    for row in session.execute(_ELIGIBLE).all():
        document = json.loads(store.get(row.text_ref))
        found = content_rules(row.subject or "", document.get("reply") or "", policy)
        if found is None:
            continue
        if not dry_run:
            if session.execute(_MOVE, {"m": row.id}).first() is None:
                continue  # it changed under us: leave it alone
            insert_verdict(session, row.id, found)
            session.execute(_DROP_JOB, {"m": row.id})
        moved += 1
    log.info("respam tenant=%s moved=%d dry_run=%s", tenant_id, moved, dry_run)
    return Respammed(moved)
