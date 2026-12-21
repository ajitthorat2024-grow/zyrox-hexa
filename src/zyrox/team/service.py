"""The team list, and invite, change role and remove (ADR-0033).

Reading shows only id, name, email and role: never a password hash, MFA or Google id. Disabled
people are hidden; active and invited ones are shown. Paging is keyset on `(lower(name), id)`; the
cursor is that pair, url-safe base64 encoded.

A change writes exactly one `audit_events` row in the same transaction (roles only: never a name,
email or token). The invite token is shown once; only its sha256 is stored. The last active admin
cannot be demoted or removed: admin rows are locked `for update` so two changes at once cannot
leave none.
"""

import base64
import binascii
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Row, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from zyrox.auth import tokens
from zyrox.auth.errors import AuthError

ROLES = ("admin", "supervisor", "agent", "reviewer", "ml_lead")
INVITE_DAYS = 7

_LIST = text(
    "select id, name, email, role, lower(name) as sort_key from users"
    " where status <> 'disabled'"
    " and (cast(:k as text) is null or (lower(name), id) > (cast(:k as text), cast(:i as uuid)))"
    " order by lower(name), id limit :n"
)
_FIND_EMAIL = text("select id, status from users where lower(email) = lower(:e) for update")
_ADD = text(
    "insert into users (tenant_id, email, name, role, status, invite_token_hash,"
    " invite_expires_at) values (:t, :e, :n, :r, 'invited', :h, :x)"
    " returning id, name, email, role, lower(name) as sort_key"
)
_REUSE = text(
    "update users set name = :n, role = :r, status = 'invited', invite_token_hash = :h,"
    " invite_expires_at = :x, password_hash = null, google_sub = null, mfa_secret_enc = null,"
    " mfa_enabled = false, mfa_last_step = null, failed_logins = 0, locked_until = null,"
    " updated_at = now() where id = :i"
    " returning id, name, email, role, lower(name) as sort_key"
)
_LOCK_ADMINS = text(
    "select id from users where role = 'admin' and status = 'active' order by id for update"
)
_TARGET = text(
    "select id, name, email, role, lower(name) as sort_key from users"
    " where id = :i and status <> 'disabled' for update"
)
_SET_ROLE = text("update users set role = :r, updated_at = now() where id = :i")
_DISABLE = text(
    "update users set status = 'disabled', invite_token_hash = null, invite_expires_at = null,"
    " updated_at = now() where id = :i"
)
_REVOKE = text(
    "update user_sessions set revoked_at = now() where user_id = :i and revoked_at is null"
)
_AUDIT = text(
    "insert into audit_events (tenant_id, actor_kind, actor_user_id, action, result,"
    " subject_type, subject_id, trace_id, detail)"
    " values (:t, 'user', :u, :a, 'ok', 'user', :s, :tr, cast(:d as jsonb))"
)


@dataclass(frozen=True)
class UserRow:
    id: UUID
    name: str
    email: str
    role: str
    sort_key: str


def encode_cursor(row: UserRow) -> str:
    raw = f"{row.id}|{row.sort_key}".encode()
    return base64.urlsafe_b64encode(raw).decode()


def decode_cursor(cursor: str) -> tuple[str, UUID] | None:
    """The `(sort key, id)` a cursor stands for, or None if it is not one of ours."""
    # The key is lower(name), the same expression and collation as the SQL order by.
    try:
        raw = base64.b64decode(cursor.encode(), altchars=b"-_", validate=True).decode()
        ident, _, key = raw.partition("|")
        if "\x00" in key:  # Postgres text cannot hold NUL
            return None
        return key, UUID(ident)
    except (ValueError, binascii.Error):
        return None


def list_users(session: Session, *, after: tuple[str, UUID] | None, limit: int) -> list[UserRow]:
    """Up to `limit` people after the cursor, in name order (RLS keeps it to one tenant)."""
    key, ident = after if after else (None, None)
    rows = session.execute(_LIST, {"k": key, "i": ident, "n": limit}).all()
    return [UserRow(r.id, r.name, r.email, r.role, r.sort_key) for r in rows]


@dataclass(frozen=True)
class Invited:
    user: UserRow
    token: str
    expires_at: datetime


def _row(r: Row[Any]) -> UserRow:
    return UserRow(r.id, r.name, r.email, r.role, r.sort_key)


def _audit(
    session: Session,
    tenant_id: UUID,
    actor_id: UUID,
    action: str,
    subject: UUID,
    detail: dict[str, str],
    trace_id: str,
) -> None:
    session.execute(
        _AUDIT,
        {
            "t": tenant_id,
            "u": actor_id,
            "a": action,
            "s": str(subject),
            "tr": trace_id,
            "d": json.dumps(detail),
        },
    )


def _check_role(role: str) -> None:
    if role not in ROLES:
        raise AuthError(422, "invalid_role", "That role is not one of the roles.")


def invite(
    session: Session,
    tenant_id: UUID,
    actor_id: UUID,
    name: str,
    email: str,
    role: str,
    trace_id: str,
) -> Invited:
    """Add a person as `invited` (or re-invite a removed one) and mint the one-time token."""
    _check_role(role)
    taken = AuthError(409, "email_taken", "That address cannot be invited.")
    existing = session.execute(_FIND_EMAIL, {"e": email}).first()
    if existing is not None and existing.status != "disabled":
        raise taken
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(days=INVITE_DAYS)
    values = {"n": name, "r": role, "h": tokens.hash_token(token), "x": expires_at}
    if existing is not None:
        row = session.execute(_REUSE, {**values, "i": existing.id}).one()
    else:
        try:
            # A savepoint: the email may belong to another tenant, which RLS hides from the
            # lookup above but the global unique index still refuses.
            with session.begin_nested():
                row = session.execute(_ADD, {**values, "t": tenant_id, "e": email}).one()
        except IntegrityError:
            raise taken from None
    user = _row(row)
    _audit(session, tenant_id, actor_id, "users.invite", user.id, {"role": role}, trace_id)
    return Invited(user, token, expires_at)


def _guard(session: Session, actor_id: UUID, user_id: UUID) -> Row[Any]:
    """Lock the admins and the target; refuse a self change and emptying the admin list."""
    admins = {r.id for r in session.execute(_LOCK_ADMINS)}
    target = session.execute(_TARGET, {"i": user_id}).first()
    if target is None:
        raise AuthError(404, "not_found", "That person was not found.")
    if user_id == actor_id:
        raise AuthError(409, "cannot_change_self", "You cannot change your own role or access.")
    if target.id in admins and not admins - {target.id}:
        raise AuthError(409, "last_admin", "There must always be one admin.")
    return target


def change_role(
    session: Session, tenant_id: UUID, actor_id: UUID, user_id: UUID, role: str, trace_id: str
) -> UserRow:
    _check_role(role)
    target = _guard(session, actor_id, user_id)
    old: str = target.role
    if old == role:
        return _row(target)
    session.execute(_SET_ROLE, {"r": role, "i": user_id})
    _audit(
        session,
        tenant_id,
        actor_id,
        "users.role_change",
        user_id,
        {"old_role": old, "new_role": role},
        trace_id,
    )
    return UserRow(target.id, target.name, target.email, role, target.sort_key)


def remove(session: Session, tenant_id: UUID, actor_id: UUID, user_id: UUID, trace_id: str) -> None:
    """Soft remove: disabled, link cleared, sessions revoked."""
    _guard(session, actor_id, user_id)
    session.execute(_DISABLE, {"i": user_id})
    session.execute(_REVOKE, {"i": user_id})
    _audit(session, tenant_id, actor_id, "users.remove", user_id, {}, trace_id)


def new_trace_id() -> str:
    return uuid4().hex
