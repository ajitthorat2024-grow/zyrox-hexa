"""One trace, built from the `audit_events` rows that share a trace id (read-only).

Ids and codes only. Step names come from one fixed table; step text is a fixed phrase plus a few
whitelisted scalars (gate, mode, result, duration). No other `detail` key, subject id or actor is
read. No mail table is joined; RLS keeps the read to one tenant.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

MAX_STEPS = 200

# action code -> (fixed step name, status). Anything else is "Other step".
_STEPS: dict[str, tuple[str, str]] = {
    "ingest.received": ("Email received", "info"),
    "ingest.quarantined": ("Held back at intake", "blocked"),
    "spam.checked": ("Spam check", "ok"),
    "message.classified": ("Classified", "ai"),
    "compose.decided": ("Reply decided", "ai"),
    "send.blocked": ("Send blocked", "blocked"),
    "review.approved": ("Approved by a person", "ok"),
    "message.escalated": ("Sent to a person", "info"),
    "send.sent": ("Reply sent", "sent"),
}
_OTHER = ("Other step", "info")
_MODES = {"auto_send": "Auto-send", "draft": "Needs approval"}
_RESULTS = {"ok", "blocked", "error", "auto_replied", "approved"}

# Written whole; the only value is a bound parameter. No tenant filter by hand: RLS does it.
_SELECT = text(
    """select at, action, gate, result, detail->>'mode' as mode, detail->>'topic' as topic,
 detail->>'customer_ref' as customer_ref, detail->>'manifest_id' as manifest_id,
 detail->>'policy_version' as policy_version, detail->>'model_version' as model_version,
 detail->>'duration_ms' as duration_ms
from audit_events where trace_id = :t order by at, id limit :n"""
)


@dataclass(frozen=True)
class StepData:
    name: str
    detail: str
    offset_ms: int
    status: str
    gate: str | None


@dataclass(frozen=True)
class TraceData:
    trace_id: str
    customer: str
    topic: str
    started_at: datetime
    total_ms: int
    steps: list[StepData]
    model_version: str
    policy_version: str
    manifest_id: str


def _detail(row: Any) -> str:
    parts: list[str] = []
    if row.action == "compose.decided" and row.mode in _MODES:
        parts.append(_MODES[row.mode])
    if row.gate:
        parts.append(f"Gate {row.gate}")
    if row.result in _RESULTS and row.action in _STEPS:
        parts.append(f"Result: {row.result}")
    if row.duration_ms and row.duration_ms.isascii() and row.duration_ms.isdigit():
        parts.append(f"{int(row.duration_ms)} ms")
    return ". ".join(parts)


def _first(rows: Sequence[Any], field: str) -> str:
    return next((str(getattr(r, field)) for r in rows if getattr(r, field)), "")


def get_trace(session: Session, trace_id: str) -> TraceData | None:
    """The trace of this tenant, or None when there are no rows (unknown or someone else's)."""
    rows = session.execute(_SELECT, {"t": trace_id, "n": MAX_STEPS}).all()
    if not rows:
        return None
    first_at = rows[0].at
    steps = []
    for r in rows:
        name, status = _STEPS.get(r.action, _OTHER)
        known = r.action in _STEPS
        steps.append(
            StepData(
                name=name,
                detail=_detail(r) if known else "",
                offset_ms=max(0, int((r.at - first_at).total_seconds() * 1000)),
                status=status,
                gate=r.gate,
            )
        )
    return TraceData(
        trace_id=trace_id,
        customer=_first(rows, "customer_ref"),
        topic=_first(rows, "topic"),
        started_at=first_at,
        total_ms=steps[-1].offset_ms,
        steps=steps,
        model_version=_first(rows, "model_version"),
        policy_version=_first(rows, "policy_version"),
        manifest_id=_first(rows, "manifest_id"),
    )
