"""Create the first admin for local development: `make seed`.

You choose the password (typed at a prompt, or in SEED_ADMIN_PASSWORD), so it is never printed.
The authenticator key is drawn once as a QR code, for you to scan with an authenticator app.
"""

import argparse
import getpass
import os
import sys

import segno
from sqlalchemy import create_engine

from zyrox.auth.seed import seed_admin
from zyrox.common.config import get_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", default="admin@zyrox.local")
    parser.add_argument("--tenant", default="Acme Retail")
    args = parser.parse_args(argv)

    settings = get_settings()
    if settings.environment != "local":
        print("Refusing: this script only seeds a local database.", file=sys.stderr)
        return 1
    chosen = os.environ.get("SEED_ADMIN_PASSWORD") or getpass.getpass(
        "Choose a password (12+ characters): "
    )
    engine = create_engine(settings.migration_database_url.get_secret_value())
    try:
        result = seed_admin(engine, args.email, args.tenant, chosen)
    except ValueError as error:
        print(f"Not created: {error}", file=sys.stderr)
        return 1
    if not result.created:
        print(f"{args.email} already exists. Nothing changed.")
        return 0
    print(f"Created admin {args.email} in tenant '{args.tenant}'.")
    print("Scan this with an authenticator app (Google Authenticator, Authy, 1Password):")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    segno.make(result.totp_uri or "", error="m").terminal(compact=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
