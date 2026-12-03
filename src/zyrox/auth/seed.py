"""Create the first admin of a tenant. Runs as the owner role, from a script, never from the API."""

import json
import secrets
from dataclasses import dataclass

from sqlalchemy import Engine, text

from zyrox.auth import passwords, tokens, totp


@dataclass(frozen=True)
class SeedResult:
    created: bool
    email: str
    password: str | None  # shown once, only when this call created the user
    totp_secret: str | None
    totp_uri: str | None


def create_user(
    owner_engine: Engine,
    *,
    email: str,
    tenant_name: str,
    role: str,
    password: str,
    name: str = "Admin",
    authenticator_secret: str | None = None,
) -> bool:
    """Add one user, and the tenant if it is new. False if the email already exists.

    With `authenticator_secret` the user already has an authenticator; without it an admin is
    taken through enrollment at first sign-in.
    """
    with owner_engine.begin() as connection:
        existing = connection.execute(
            text("select 1 from users where lower(email) = lower(:e)"), {"e": email}
        ).first()
        if existing:
            return False
        tenant_id = connection.execute(
            text("select id from tenants where name = :n"), {"n": tenant_name}
        ).scalar()
        if tenant_id is None:
            tenant_id = connection.execute(
                text("insert into tenants (name) values (:n) returning id"), {"n": tenant_name}
            ).scalar_one()
            connection.execute(
                text("insert into tenant_settings (tenant_id) values (:t)"), {"t": tenant_id}
            )
        user_id = connection.execute(
            text(
                "insert into users (tenant_id, email, name, role, password_hash, mfa_secret_enc,"
                " mfa_enabled) values (:t, :e, :n, :r, :p, :m, :f) returning id"
            ),
            {
                "t": tenant_id,
                "e": email,
                "n": name,
                "r": role,
                "p": passwords.hash_password(password),
                "m": tokens.encrypt_secret(authenticator_secret) if authenticator_secret else None,
                "f": authenticator_secret is not None,
            },
        ).scalar_one()
        connection.execute(
            text(
                "insert into audit_events (tenant_id, actor_kind, action, result, subject_type,"
                " subject_id, detail) values (:t, 'system', 'user.seeded', 'ok', 'user', :u,"
                " cast(:d as jsonb))"
            ),
            {"t": tenant_id, "u": str(user_id), "d": json.dumps({"role": role})},
        )
    return True


def seed_admin(
    owner_engine: Engine,
    email: str,
    tenant_name: str,
    password: str | None = None,
) -> SeedResult:
    """Idempotent: an email that already exists is left exactly as it is."""
    password = password or secrets.token_urlsafe(18)
    secret = totp.new_secret()
    created = create_user(
        owner_engine,
        email=email,
        tenant_name=tenant_name,
        role="admin",
        password=password,
        authenticator_secret=secret,
    )
    if not created:
        return SeedResult(False, email, None, None, None)
    return SeedResult(True, email, password, secret, totp.provisioning_uri(secret, email))
