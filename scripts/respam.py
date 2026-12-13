"""Run the spam content rules on a tenant's existing mail: `python -m scripts.respam`.

Moves ready mail that has no spam verdict and no human label to Spam when two rule groups match
(ADR-0021). Prints counts only. Local development only.
"""

import argparse
import sys

from sqlalchemy import create_engine, text

from zyrox.common.config import get_settings
from zyrox.common.db import make_engine, tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.spam.respam import respam


def open_store() -> ObjectStore:
    return ObjectStore.from_settings(get_settings())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", default="Acme Retail", help="the tenant's name")
    parser.add_argument("--dry-run", action="store_true", help="count, write nothing")
    args = parser.parse_args(argv)
    settings = get_settings()
    if settings.environment != "local":
        print("Refusing: this is a local development tool.", file=sys.stderr)
        return 1
    owner = create_engine(settings.migration_database_url.get_secret_value())
    with owner.connect() as c:
        tenant = c.execute(
            text("select id from tenants where name = :n"), {"n": args.tenant}
        ).scalar()
    if tenant is None:
        print("No such tenant.", file=sys.stderr)
        return 1
    with tenant_session(make_engine(), tenant) as session:
        result = respam(session, open_store(), tenant, dry_run=args.dry_run)
    print(f"{'would move' if args.dry_run else 'moved'} {result.moved}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
