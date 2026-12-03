"""Create the fixed users the browser sign-in tests use. Local database only.

Secrets are derived from names, so the tests can compute the same codes without sharing a file.
"""

import base64
import hashlib
import sys

from sqlalchemy import create_engine, text

from zyrox.auth.seed import create_user
from zyrox.common.config import get_settings

TENANT = "E2E Co"
PASSWORD = "e2e-correct-horse-battery"  # noqa: S105  (a test-only value)
# name -> (role, has an authenticator already)
USERS = {
    "asha": ("admin", True),
    "new-admin": ("admin", False),
    "lockme": ("supervisor", True),
    "agent": ("agent", False),
    "again": ("admin", True),
}


def email_for(name: str) -> str:
    return f"{name}@e2e.test"


def secret_for(name: str) -> str:
    digest = hashlib.sha256(f"zyrox-e2e:{name}".encode()).digest()[:20]
    return base64.b32encode(digest).decode().rstrip("=")


def main() -> int:
    settings = get_settings()
    if settings.environment != "local":
        print("Refusing: the e2e users are for a local database only.", file=sys.stderr)
        return 1
    engine = create_engine(settings.migration_database_url.get_secret_value())
    with engine.begin() as connection:  # start from a clean slate every run
        tenant = connection.execute(
            text("select id from tenants where name = :n"), {"n": TENANT}
        ).scalar()
        if tenant is not None:
            connection.execute(text("delete from audit_events where tenant_id = :t"), {"t": tenant})
            connection.execute(
                text("delete from user_sessions where tenant_id = :t"), {"t": tenant}
            )
            connection.execute(
                text("delete from tenant_settings where tenant_id = :t"), {"t": tenant}
            )
            connection.execute(text("delete from users where tenant_id = :t"), {"t": tenant})
            connection.execute(text("delete from tenants where id = :t"), {"t": tenant})
    for name, (role, enrolled) in USERS.items():
        create_user(
            engine,
            email=email_for(name),
            tenant_name=TENANT,
            role=role,
            password=PASSWORD,
            name=f"{name.replace('-', ' ').title()} Tester",
            authenticator_secret=secret_for(name) if enrolled else None,
        )
    print(f"Created {len(USERS)} e2e users in '{TENANT}'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
