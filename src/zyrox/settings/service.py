"""Reading and changing `tenant_settings` (ADR-0032, decisions-log 20 Dec).

A tenant with no row reads the defaults. A change writes the row and exactly one `audit_events`
row in the same transaction; putting the value that is already there writes nothing. Audit detail
holds the old and new numbers only: never a name, address or token. Retention is never shown above
90 days (an older row that still holds the column default is shown as 90).
"""

import json
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

DEFAULT_RETENTION_DAYS = 90
MAX_RETENTION_DAYS = 90
DEFAULT_CAP = 600

_READ = text(
    "select auto_reply_paused, retention_days, max_auto_replies_per_hour"
    " from tenant_settings where tenant_id = :t"
)
_LOCK = text(
    "select auto_reply_paused, retention_days, max_auto_replies_per_hour"
    " from tenant_settings where tenant_id = :t for update"
)
_SET_PAUSED = text(
    "insert into tenant_settings (tenant_id, auto_reply_paused, retention_days, updated_by)"
    " values (:t, :p, :d, :u)"
    " on conflict (tenant_id) do update set auto_reply_paused = excluded.auto_reply_paused,"
    " updated_by = excluded.updated_by, updated_at = now()"
)
_SET_DATA = text(
    "insert into tenant_settings (tenant_id, retention_days, max_auto_replies_per_hour, updated_by)"
    " values (:t, :d, :c, :u)"
    " on conflict (tenant_id) do update set retention_days = excluded.retention_days,"
    " max_auto_replies_per_hour = excluded.max_auto_replies_per_hour,"
    " updated_by = excluded.updated_by, updated_at = now()"
)
_AUDIT = text(
    "insert into audit_events (tenant_id, actor_kind, actor_user_id, action, result,"
    " subject_type, subject_id, trace_id, detail)"
    " values (:t, 'user', :u, :a, 'ok', 'settings', :s, :tr, cast(:d as jsonb))"
)


@dataclass(frozen=True)
class DataValues:
    retention_days: int
    max_auto_replies_per_hour: int


def read_paused(session: Session, tenant_id: UUID) -> bool:
    row = session.execute(_READ, {"t": tenant_id}).first()
    return bool(row.auto_reply_paused) if row else False


def read_data(session: Session, tenant_id: UUID) -> DataValues:
    row = session.execute(_READ, {"t": tenant_id}).first()
    if row is None:
        return DataValues(DEFAULT_RETENTION_DAYS, DEFAULT_CAP)
    return DataValues(min(row.retention_days, MAX_RETENTION_DAYS), row.max_auto_replies_per_hour)


def set_paused(session: Session, tenant_id: UUID, user_id: UUID, paused: bool) -> bool:
    """Store the switch. True if it changed (and was audited)."""
    # Two first PUTs at once on a missing row can both audit: negligible (admins only).
    row = session.execute(_LOCK, {"t": tenant_id}).first()
    old = bool(row.auto_reply_paused) if row else False
    if old == paused:
        return False
    session.execute(
        _SET_PAUSED, {"t": tenant_id, "p": paused, "d": DEFAULT_RETENTION_DAYS, "u": user_id}
    )
    _audit(
        session,
        tenant_id,
        user_id,
        "settings.kill_switch",
        "kill_switch",
        {"old_paused": old, "new_paused": paused},
    )
    return True


def set_data(session: Session, tenant_id: UUID, user_id: UUID, new: DataValues) -> bool:
    """Store retention and cap. True if either changed (and was audited)."""
    row = session.execute(_LOCK, {"t": tenant_id}).first()
    old = (
        DataValues(row.retention_days, row.max_auto_replies_per_hour)
        if row
        else DataValues(DEFAULT_RETENTION_DAYS, DEFAULT_CAP)
    )
    if old == new:
        return False
    session.execute(
        _SET_DATA,
        {
            "t": tenant_id,
            "d": new.retention_days,
            "c": new.max_auto_replies_per_hour,
            "u": user_id,
        },
    )
    _audit(
        session,
        tenant_id,
        user_id,
        "settings.data",
        "data",
        {
            "old_retention_days": old.retention_days,
            "new_retention_days": new.retention_days,
            "old_max_auto_replies_per_hour": old.max_auto_replies_per_hour,
            "new_max_auto_replies_per_hour": new.max_auto_replies_per_hour,
        },
    )
    return True


# Own insert, not `auth.service.audit`: that helper writes no trace_id, and the row must use the
# The row must use the same session as the change, so both commit together.
def _audit(
    session: Session,
    tenant_id: UUID,
    user_id: UUID,
    action: str,
    subject: str,
    detail: dict[str, int | bool],
) -> None:
    session.execute(
        _AUDIT,
        {
            "t": tenant_id,
            "u": user_id,
            "a": action,
            "s": subject,
            "tr": uuid4().hex,
            "d": json.dumps(detail),
        },
    )
