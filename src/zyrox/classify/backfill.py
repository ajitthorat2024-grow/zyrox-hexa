"""Fill the blank action level on old phrase-rule rows (CLS-FIX-b).

Before the rules tier set a level, a phrase match was stored with a blank one, so it never showed
under "Needs you". This sets the level from the rule's intent. Only untouched phrase-rule rows are
changed: no topic, intent, confidence, method, reason or flag is edited, rows a person labelled are
skipped, and needs-person rows stay blank. Counts only in the audit event.
"""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from zyrox.classify.rules import RULE_ACTION_LEVEL
from zyrox.classify.service import RULE_REASON
from zyrox.common.audit import record_system_event

COUNT_SQL = text(
    "select count(*) from classifications c"
    " where c.method = 'rule' and (c.action_level is null or c.action_level = '')"
    " and c.needs_person = false and c.reason = :reason and c.intent = :intent"
    " and not exists (select 1 from corrections k"
    " where k.inbound_message_id = c.inbound_message_id and k.source = 'human')"
)
UPDATE_SQL = text(
    "with done as (update classifications c set action_level = :level"
    " where c.method = 'rule' and (c.action_level is null or c.action_level = '')"
    " and c.needs_person = false and c.reason = :reason and c.intent = :intent"
    " and not exists (select 1 from corrections k"
    " where k.inbound_message_id = c.inbound_message_id and k.source = 'human')"
    " returning c.id) select count(*) from done"
)


@dataclass(frozen=True)
class Backfilled:
    updated: int


def backfill_action_level(session: Session, *, dry_run: bool = False) -> Backfilled:
    """Run inside a tenant session: row-level security limits it to that tenant."""
    total = 0
    for intent, level in RULE_ACTION_LEVEL.items():
        params = {"reason": RULE_REASON, "intent": intent}
        if dry_run:
            total += int(session.execute(COUNT_SQL, params).scalar_one())
        else:
            total += int(session.execute(UPDATE_SQL, {**params, "level": level}).scalar_one())
    if total and not dry_run:
        current = session.execute(text("select current_setting('app.tenant_id')")).scalar_one()
        tenant = UUID(str(current))
        record_system_event(
            session,
            tenant,
            "classification.backfilled",
            "ok",
            "tenant",
            str(tenant),
            {"updated": total},
        )
    return Backfilled(total)
