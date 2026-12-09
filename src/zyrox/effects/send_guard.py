"""The only way out for outgoing mail (ADR-0012).

Every outgoing message, from any code path, must go through `dispatch`. It reads the mailbox's
`send_mode` and calls the supplied sender only when the mode is `live`. A `draft_only` mailbox
(the default for every mailbox) never sends: the attempt is refused with `SendBlocked` and recorded
as a `send.blocked` audit event with ids only, never mail text.

A test fails if code outside this package uses an SMTP or Gmail send call, so a new send path
cannot bypass the guard unnoticed.
"""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import Engine, text

from zyrox.common.audit import record_system_event
from zyrox.common.db import tenant_session

DRAFT_ONLY = "draft_only"
LIVE = "live"


class SendBlocked(Exception):
    """The mailbox is draft-only (or unknown), so nothing was sent."""


def send_mode(engine: Engine, tenant_id: UUID, account_id: UUID) -> str | None:
    with tenant_session(engine, tenant_id) as session:
        mode = session.execute(
            text("select send_mode from channel_accounts where id = :a"), {"a": account_id}
        ).scalar_one_or_none()
    return None if mode is None else str(mode)


def dispatch(
    engine: Engine,
    tenant_id: UUID,
    account_id: UUID,
    send: Callable[[], None],
    *,
    reason: str = "reply",
) -> None:
    """Run `send` only if this mailbox is `live`. Otherwise record the refusal and raise."""
    mode = send_mode(engine, tenant_id, account_id)
    if mode != LIVE:
        with tenant_session(engine, tenant_id) as session:
            record_system_event(
                session,
                tenant_id,
                "send.blocked",
                "blocked",
                "channel_account",
                str(account_id),
                {"send_mode": mode or "unknown", "reason": reason},
            )
        raise SendBlocked(f"mailbox is {mode or 'unknown'}: nothing was sent")
    send()
