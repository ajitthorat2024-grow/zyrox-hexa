"""Make a REST mailbox for local development and print its API key once: `make rest-account`.

The key cannot be shown again (only its hash is stored). The Connectors screen replaces this in M8.
"""

import argparse
import sys

from sqlalchemy import create_engine, text

from zyrox.common.config import get_settings
from zyrox.common.db import make_engine
from zyrox.connectors.rest import create_account


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", default="Acme Retail", help="tenant name (from make seed)")
    parser.add_argument("--address", default="support@acme.example")
    args = parser.parse_args(argv)

    settings = get_settings()
    if settings.environment != "local":
        print("Refusing: this script only works on a local database.", file=sys.stderr)
        return 1
    owner = create_engine(settings.migration_database_url.get_secret_value())
    with owner.connect() as connection:
        tenant = connection.execute(
            text("select id from tenants where name = :n order by created_at limit 1"),
            {"n": args.tenant},
        ).scalar_one_or_none()
    owner.dispose()
    if tenant is None:
        print(f"No tenant named {args.tenant!r}. Run `make seed` first.", file=sys.stderr)
        return 1
    engine = make_engine()
    try:
        account_id, key = create_account(engine, tenant, args.address, "REST ingest")
    finally:
        engine.dispose()
    print(f"Created REST mailbox {args.address} ({account_id}).")
    print("API key (shown once, copy it now):")
    print(key)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
