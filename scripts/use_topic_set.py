"""Switch a tenant's topics to a named set (local development only):
`python -m scripts.use_topic_set --set demo`.

`support` is the product default. `demo` fits a personal inbox (job alerts, bank messages,
orders, newsletters, security, mail that needs a reply). Topics outside the set are switched off,
not deleted. Refuses to run outside `ENVIRONMENT=local`.
"""

import argparse
import sys

from sqlalchemy import create_engine, text

from zyrox.classify.topics import TOPIC_SETS, apply_topic_set
from zyrox.common.config import get_settings
from zyrox.common.db import make_engine, tenant_session


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", dest="set_name", choices=sorted(TOPIC_SETS), required=True)
    parser.add_argument("--tenant", default="Acme Retail", help="the tenant's name")
    args = parser.parse_args(argv)
    settings = get_settings()
    if settings.environment != "local":
        print("Refusing: topic sets are a local development tool.", file=sys.stderr)
        return 1
    with create_engine(settings.migration_database_url.get_secret_value()).connect() as owner:
        tenant = owner.execute(
            text("select id from tenants where name = :n"), {"n": args.tenant}
        ).scalar()
    if tenant is None:
        print("No such tenant.", file=sys.stderr)
        return 1
    with tenant_session(make_engine(), tenant) as session:
        names = apply_topic_set(session, args.set_name)
    print(f"{args.tenant}: {len(names)} active topics: {', '.join(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
