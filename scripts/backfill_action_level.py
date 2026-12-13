"""Fill the blank action level on old phrase-rule rows: `python -m scripts.backfill_action_level`.

Only untouched phrase-rule rows change; rows a person labelled are skipped. `--dry-run` counts and
writes nothing. Prints counts only. Local development only.
"""

import argparse
import sys

from sqlalchemy import create_engine, text

from zyrox.classify.backfill import backfill_action_level
from zyrox.common.config import get_settings
from zyrox.common.db import make_engine, tenant_session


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
        result = backfill_action_level(session, dry_run=args.dry_run)
    print(f"{'would update' if args.dry_run else 'updated'} {result.updated}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
