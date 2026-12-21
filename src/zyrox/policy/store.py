"""Policy versions in the database and the `compose.decided` audit row (ADR-0025)."""

from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from zyrox.common.audit import record_system_event
from zyrox.policy.loader import PolicyDecision, PolicyDoc, load_policy

DEFAULT_FILE = Path(__file__).resolve().parents[3] / "policies" / "default.yaml"

_ACTIVE = text("select version, doc from policies where active")


def ensure_policy(session: Session) -> tuple[int, PolicyDoc]:
    """The tenant's active policy, seeded from the default file on first use. Never updates."""
    row = session.execute(_ACTIVE).first()
    if row is None:
        seed = load_policy(DEFAULT_FILE)
        session.execute(
            text(
                "insert into policies (tenant_id, version, doc, active) values"
                " (nullif(current_setting('app.tenant_id', true), '')::uuid, :v,"
                " cast(:d as jsonb), true) on conflict do nothing"
            ),
            {"v": seed.version, "d": seed.model_dump_json()},
        )
        row = session.execute(_ACTIVE).one()
    return int(row.version), PolicyDoc.model_validate(row.doc)


def read_policy(session: Session) -> tuple[int, PolicyDoc]:
    """The active policy, or the default file as v1 when there is no row. Selects only."""
    row = session.execute(_ACTIVE).first()
    if row is None:
        seed = load_policy(DEFAULT_FILE)
        return seed.version, seed
    return int(row.version), PolicyDoc.model_validate(row.doc)


def record_decision(
    session: Session,
    tenant_id: UUID,
    message_id: UUID,
    decision: PolicyDecision,
    *,
    trace_id: str,
    intent: str,
    confidence: float,
    extra: dict[str, Any] | None = None,
) -> None:
    """Ids, codes and numbers only: no amount, name or text from the mail."""
    record_system_event(
        session,
        tenant_id,
        "compose.decided",
        "ok",
        "inbound_message",
        str(message_id),
        {
            "policy_version": decision.policy_version,
            "mode": decision.mode,
            "reason_code": decision.reason_code,
            "intent": intent,
            "confidence": confidence,
            **(extra or {}),
        },
        trace_id=trace_id,
    )
