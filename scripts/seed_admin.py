"""Create the first admin for local development: `make seed`. Prints the password once."""

import argparse
import sys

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
    engine = create_engine(settings.migration_database_url.get_secret_value())
    result = seed_admin(engine, args.email, args.tenant)
    if not result.created:
        print(f"{result.email} already exists. Nothing changed.")
        return 0
    print(f"Created admin {result.email} in tenant '{args.tenant}'.")
    print(f"  Password:        {result.password}   (shown once)")
    print(f"  Authenticator:   add this key to an authenticator app: {result.totp_secret}")
    print(f"  Or open the QR:  {result.totp_uri}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
