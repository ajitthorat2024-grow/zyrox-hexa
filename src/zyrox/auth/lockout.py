"""Lock an account after repeated wrong passwords (5 failures, then 15 minutes)."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

MAX_FAILURES = 5
LOCK_FOR = timedelta(minutes=15)


@dataclass(frozen=True)
class LockState:
    failed_logins: int
    locked_until: datetime | None


def is_locked(state: LockState, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    return state.locked_until is not None and state.locked_until > now


def after_failure(state: LockState, now: datetime | None = None) -> LockState:
    now = now or datetime.now(UTC)
    if state.locked_until is not None and state.locked_until <= now:
        state = LockState(0, None)  # an old lock has expired: count from zero
    failed = state.failed_logins + 1
    if failed >= MAX_FAILURES:
        return LockState(failed, now + LOCK_FOR)
    return LockState(failed, state.locked_until)


def after_success() -> LockState:
    return LockState(0, None)
