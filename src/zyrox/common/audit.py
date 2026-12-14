"""Audit rows written by the system itself (no signed-in person). Append-only, no mail text.

People's own actions are written by `zyrox.auth.service.audit`; this is for things the platform
did on its own, such as skipping a message it must not take in.
"""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session


def record_system_event(
    session: Session,
    tenant_id: UUID,
    action: str,
    result: str,
    subject_type: str,
    subject_id: str,
    detail: dict[str, Any] | None = None,
    trace_id: str | None = None,
) -> None:
    """`detail` holds ids and numbers only: never email text, addresses, tokens or secrets."""
    session.execute(
        text(
            "insert into audit_events (tenant_id, actor_kind, action, result, subject_type,"
            " subject_id, detail, trace_id) values (:t, 'system', :a, :r, :st, :si,"
            " cast(:d as jsonb), :tr)"
        ),
        {
            "t": tenant_id,
            "a": action,
            "r": result,
            "st": subject_type,
            "si": subject_id,
            "d": json.dumps(detail or {}),
            "tr": trace_id,
        },
    )
