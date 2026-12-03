"""Sign-in, authenticator codes, sessions and sign-out, with every step written to audit_events.

Nothing here knows about HTTP. A failure is recorded first and raised afterwards, because raising
inside a transaction would roll the audit row back.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from zyrox.auth import lockout, passwords, tokens, totp
from zyrox.auth.errors import AuthError
from zyrox.common.db import tenant_session

PENDING_FOR = timedelta(minutes=10)  # time allowed to type the authenticator code
SESSION_FOR = timedelta(hours=12)
REMEMBERED_FOR = timedelta(days=30)

BAD_CREDENTIALS = AuthError(401, "bad_credentials", "The email or password is not right.")
LOCKED = AuthError(423, "locked", "Too many tries. Your account is locked for 15 minutes.")
BAD_CODE = AuthError(401, "bad_code", "That code is not right. Check your authenticator app.")
NO_SESSION = AuthError(401, "unauthenticated", "Sign in to continue.")


@dataclass(frozen=True)
class Identity:
    tenant_id: UUID
    tenant_name: str
    user_id: UUID
    name: str
    email: str
    role: str
    session_hash: str


@dataclass(frozen=True)
class NewSession:
    cookie: str
    remember: bool
    mfa_required: bool
    identity: Identity | None  # set once sign-in is complete


def audit(
    session: Session,
    tenant_id: UUID,
    action: str,
    result: str,
    user_id: UUID | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """One row of history. `detail` never holds passwords, codes, tokens or email text."""
    session.execute(
        text(
            "insert into audit_events (tenant_id, actor_kind, actor_user_id, action, result,"
            " subject_type, subject_id, detail)"
            " values (:t, 'user', :u, :a, :r, 'user', :u, cast(:d as jsonb))"
        ),
        {"t": tenant_id, "u": user_id, "a": action, "r": result, "d": _json(detail or {})},
    )


def _json(value: dict[str, Any]) -> str:
    return json.dumps(value)


def parse_cookie(cookie: str | None) -> tuple[UUID, str] | None:
    """The cookie is `<tenant id>.<random token>`: the tenant id only says where to look."""
    if not cookie or "." not in cookie:
        return None
    tenant, _, token = cookie.partition(".")
    try:
        return UUID(tenant), token
    except ValueError:
        return None


def _create_session(
    session: Session,
    tenant_id: UUID,
    user_id: UUID,
    *,
    mfa_passed: bool,
    remember: bool,
    device: str | None,
) -> str:
    token = tokens.new_session_token()
    lifetime = (REMEMBERED_FOR if remember else SESSION_FOR) if mfa_passed else PENDING_FOR
    session.execute(
        text(
            "insert into user_sessions (tenant_id, user_id, refresh_hash, mfa_passed, remember,"
            " device, expires_at) values (:t, :u, :h, :m, :r, :d, :e)"
        ),
        {
            "t": tenant_id,
            "u": user_id,
            "h": tokens.hash_token(token),
            "m": mfa_passed,
            "r": remember,
            "d": (device or "")[:200] or None,
            "e": datetime.now(UTC) + lifetime,
        },
    )
    return f"{tenant_id}.{token}"


def _identity(session: Session, tenant_id: UUID, token_hash: str) -> Identity:
    row = session.execute(
        text(
            "select u.id, u.name, u.email, u.role, t.name as tenant_name from users u"
            " join tenants t on t.id = u.tenant_id"
            " join user_sessions s on s.user_id = u.id where s.refresh_hash = :h"
        ),
        {"h": token_hash},
    ).one()
    return Identity(tenant_id, row.tenant_name, row.id, row.name, row.email, row.role, token_hash)


def login(
    engine: Engine, email: str, password: str, remember: bool, device: str | None = None
) -> NewSession:
    with engine.connect() as connection:
        found = connection.execute(
            text("select * from auth_find_user(:e)"), {"e": email.strip()}
        ).one_or_none()
    # Always check a hash, so an unknown email costs as much time as a wrong password.
    password_ok = passwords.verify_password(password, found.password_hash if found else None)
    if found is None:
        raise BAD_CREDENTIALS

    now = datetime.now(UTC)
    state = lockout.LockState(found.failed_logins, found.locked_until)
    failure: AuthError | None = None
    created: NewSession | None = None
    with tenant_session(engine, found.tenant_id) as session:
        if found.status != "active":
            audit(
                session, found.tenant_id, "auth.password", "failed", found.id, {"why": "not_active"}
            )
            failure = BAD_CREDENTIALS
        elif lockout.is_locked(state, now):
            audit(session, found.tenant_id, "auth.password", "locked", found.id)
            failure = LOCKED
        elif not password_ok:
            new = lockout.after_failure(state, now)
            session.execute(
                text("update users set failed_logins = :f, locked_until = :l where id = :id"),
                {"f": new.failed_logins, "l": new.locked_until, "id": found.id},
            )
            just_locked = lockout.is_locked(new, now)
            audit(
                session,
                found.tenant_id,
                "auth.password",
                "locked" if just_locked else "failed",
                found.id,
            )
            failure = LOCKED if just_locked else BAD_CREDENTIALS
        else:
            mfa_required = bool(found.mfa_enabled)
            cookie = _create_session(
                session,
                found.tenant_id,
                found.id,
                mfa_passed=not mfa_required,
                remember=remember,
                device=device,
            )
            audit(session, found.tenant_id, "auth.password", "ok", found.id)
            identity = None
            if not mfa_required:
                session.execute(
                    text(
                        "update users set failed_logins = 0, locked_until = null,"
                        " last_login_at = now() where id = :id"
                    ),
                    {"id": found.id},
                )
                audit(session, found.tenant_id, "auth.login", "ok", found.id, {"mfa": False})
                token_hash = tokens.hash_token(cookie.partition(".")[2])
                identity = _identity(session, found.tenant_id, token_hash)
            created = NewSession(cookie, remember, mfa_required, identity)
    if failure is not None:
        raise failure
    if created is None:
        raise RuntimeError("sign-in produced neither a session nor an error")
    return created


def verify_mfa(engine: Engine, cookie: str | None, code: str) -> NewSession:
    parsed = parse_cookie(cookie)
    if parsed is None:
        raise NO_SESSION
    tenant_id, token = parsed
    failure: AuthError | None = None
    created: NewSession | None = None
    with tenant_session(engine, tenant_id) as session:
        pending = session.execute(
            text(
                "select s.id as session_id, s.remember, u.id as user_id, u.mfa_secret_enc,"
                " u.mfa_last_step, u.failed_logins, u.locked_until from user_sessions s"
                " join users u on u.id = s.user_id where s.refresh_hash = :h"
                " and s.mfa_passed = false and s.revoked_at is null and s.expires_at > now()"
                " for update of u"
            ),
            {"h": tokens.hash_token(token)},
        ).one_or_none()
        if pending is None:
            failure = NO_SESSION
        else:
            now = datetime.now(UTC)
            state = lockout.LockState(pending.failed_logins, pending.locked_until)
            secret = tokens.decrypt_secret(bytes(pending.mfa_secret_enc or b""))
            step = totp.verify(secret, code, pending.mfa_last_step) if secret else None
            if lockout.is_locked(state, now):
                audit(session, tenant_id, "auth.mfa", "locked", pending.user_id)
                failure = LOCKED
            elif step is None:
                new = lockout.after_failure(state, now)
                session.execute(
                    text("update users set failed_logins = :f, locked_until = :l where id = :id"),
                    {"f": new.failed_logins, "l": new.locked_until, "id": pending.user_id},
                )
                just_locked = lockout.is_locked(new, now)
                audit(
                    session,
                    tenant_id,
                    "auth.mfa",
                    "locked" if just_locked else "failed",
                    pending.user_id,
                )
                failure = LOCKED if just_locked else BAD_CODE
            else:
                session.execute(
                    text("update user_sessions set revoked_at = now() where id = :id"),
                    {"id": pending.session_id},
                )
                session.execute(
                    text(
                        "update users set mfa_last_step = :s, failed_logins = 0,"
                        " locked_until = null, last_login_at = now() where id = :id"
                    ),
                    {"s": step, "id": pending.user_id},
                )
                new_cookie = _create_session(
                    session,
                    tenant_id,
                    pending.user_id,
                    mfa_passed=True,
                    remember=pending.remember,
                    device=None,
                )
                audit(session, tenant_id, "auth.mfa", "ok", pending.user_id)
                audit(session, tenant_id, "auth.login", "ok", pending.user_id, {"mfa": True})
                identity = _identity(
                    session, tenant_id, tokens.hash_token(new_cookie.partition(".")[2])
                )
                created = NewSession(new_cookie, pending.remember, False, identity)
    if failure is not None:
        raise failure
    if created is None:
        raise RuntimeError("sign-in produced neither a session nor an error")
    return created


def load_identity(engine: Engine, cookie: str | None) -> Identity | None:
    """The signed-in person for this cookie, or None (also None while the code is still due)."""
    parsed = parse_cookie(cookie)
    if parsed is None:
        return None
    tenant_id, token = parsed
    token_hash = tokens.hash_token(token)
    with tenant_session(engine, tenant_id) as session:
        row = session.execute(
            text(
                "select 1 from user_sessions s join users u on u.id = s.user_id"
                " where s.refresh_hash = :h and s.mfa_passed and s.revoked_at is null"
                " and s.expires_at > now() and u.status = 'active'"
            ),
            {"h": token_hash},
        ).first()
        return _identity(session, tenant_id, token_hash) if row else None


def logout(engine: Engine, cookie: str | None) -> None:
    parsed = parse_cookie(cookie)
    if parsed is None:
        return
    tenant_id, token = parsed
    with tenant_session(engine, tenant_id) as session:
        row = session.execute(
            text(
                "update user_sessions set revoked_at = now() where refresh_hash = :h"
                " and revoked_at is null returning user_id, mfa_passed"
            ),
            {"h": tokens.hash_token(token)},
        ).one_or_none()
        if row is not None:
            audit(session, tenant_id, "auth.logout", "ok", row.user_id)


def request_password_reset(engine: Engine, email: str) -> None:
    """Records the request. Sending the reset email arrives with the email sender (M5)."""
    with engine.connect() as connection:
        found = connection.execute(
            text("select id, tenant_id, status from auth_find_user(:e)"), {"e": email.strip()}
        ).one_or_none()
    if found is not None and found.status == "active":
        with tenant_session(engine, found.tenant_id) as session:
            audit(session, found.tenant_id, "auth.password_reset_requested", "accepted", found.id)
