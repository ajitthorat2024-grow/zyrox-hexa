"""Helpers for the audit list and export tests (invented ids only, no mail text)."""

import csv
import io
import json
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text

IST = timezone(timedelta(hours=5, minutes=30))
HEADER = [
    "event_id",
    "time_utc",
    "time_ist",
    "channel",
    "customer_ref",
    "topic",
    "result",
    "actor_kind",
    "actor_id",
    "subject_type",
    "subject_id",
    "trace_id",
    "manifest_id",
    "policy_version",
]


def at(day: date, hour: int = 9, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


def ist_today() -> date:
    return datetime.now(IST).date()


def add_event(
    owner: Engine,
    tenant: UUID,
    *,
    when: datetime,
    action: str = "compose.decided",
    result: str = "ok",
    subject_type: str | None = "inbound_message",
    subject_id: str | None = None,
    trace_id: str | None = None,
    detail: dict[str, Any] | None = None,
    actor_kind: str = "system",
    actor_user_id: UUID | None = None,
) -> int:
    """Insert one audit row as the owner (the app role may only insert and read)."""
    body = {"mode": "auto_send"} if detail is None and action == "compose.decided" else detail
    with owner.begin() as c:
        return int(
            c.execute(
                text(
                    "insert into audit_events (tenant_id, at, actor_kind, actor_user_id, action,"
                    " result, subject_type, subject_id, trace_id, detail)"
                    " values (:t, :at, :k, :u, :a, :r, :st, :si, :tr, cast(:d as jsonb))"
                    " returning id"
                ),
                {
                    "t": tenant,
                    "at": when,
                    "k": actor_kind,
                    "u": actor_user_id,
                    "a": action,
                    "r": result,
                    "st": subject_type,
                    "si": subject_id,
                    "tr": trace_id,
                    "d": json.dumps(body or {}),
                },
            ).scalar_one()
        )


def add_many(owner: Engine, tenant: UUID, count: int, when: datetime) -> None:
    """`count` auto-send decisions that all share one `at` (ties are broken by id)."""
    with owner.begin() as c:
        c.execute(
            text(
                "insert into audit_events (tenant_id, at, actor_kind, action, result,"
                " subject_type, subject_id, trace_id, detail)"
                " select :t, :at, 'system', 'compose.decided', 'ok', 'inbound_message',"
                " 'bulk-' || g, 'trace-bulk-' || g, '{\"mode\": \"auto_send\"}'::jsonb"
                " from generate_series(1, :n) g"
            ),
            {"t": tenant, "at": when, "n": count},
        )


def exported_rows(owner: Engine, tenant: UUID) -> list[Any]:
    with owner.connect() as c:
        return list(
            c.execute(
                text(
                    "select id, actor_kind, actor_user_id, result, subject_type, subject_id,"
                    " trace_id, detail from audit_events"
                    " where tenant_id = :t and action = 'audit.exported' order by id"
                ),
                {"t": tenant},
            )
        )


def all_audit_text(owner: Engine, tenant: UUID) -> str:
    with owner.connect() as c:
        rows = c.execute(
            text("select action, detail::text as d from audit_events where tenant_id = :t"),
            {"t": tenant},
        )
        return " ".join(f"{r.action} {r.d}" for r in rows)


def user_id(owner: Engine, tenant: UUID) -> UUID:
    with owner.connect() as c:
        return c.execute(  # type: ignore[no-any-return]  # sqlalchemy scalar is untyped
            text("select id from users where tenant_id = :t limit 1"), {"t": tenant}
        ).scalar_one()


def parse_csv(body: str) -> tuple[list[str], list[dict[str, str]]]:
    rows = list(csv.reader(io.StringIO(body, newline="")))
    header = rows[0]
    return header, [dict(zip(header, r, strict=True)) for r in rows[1:]]
