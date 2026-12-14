"""Queue `customer_link` jobs for unlinked mail: `python -m scripts.enqueue_customer_links`.

For one tenant with an active customer source, every classified inbound message without a
`customer_links` row gets a `customer_link` job, the same job new mail gets after classification.
Safe to run again (a job already waiting is not added twice). Only jobs are written. Prints counts
only. Local development only.
"""

import argparse
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from zyrox.common.config import get_settings
from zyrox.common.db import make_engine, tenant_session
from zyrox.queue import enqueue

_HAS_SOURCE = text("select 1 from customer_sources where status = 'active' limit 1")
_FIND = text(
    "select m.id from inbound_messages m"
    " where exists (select 1 from classifications c where c.inbound_message_id = m.id)"
    " and not exists (select 1 from customer_links l where l.message_id = m.id)"
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", default="Demo Retail", help="the tenant's name")
    args = parser.parse_args(argv)
    settings = get_settings()
    if settings.environment != "local":
        print("Refusing: this is a local development tool.", file=sys.stderr)
        return 1
    try:
        with create_engine(settings.migration_database_url.get_secret_value()).connect() as owner:
            tenant = owner.execute(
                text("select id from tenants where name = :n"), {"n": args.tenant}
            ).scalar()
    except OperationalError as error:
        print(
            f"Cannot reach the database ({type(error).__name__}). Run `make up`.", file=sys.stderr
        )
        return 1
    if tenant is None:
        print("No such tenant.", file=sys.stderr)
        return 1
    queued = 0
    with tenant_session(make_engine(), tenant) as session:
        if session.execute(_HAS_SOURCE).scalar_one_or_none() is None:
            print("This tenant has no active customer source, so nothing was queued.")
            return 0
        ids = session.execute(_FIND).scalars().all()
        for message_id in ids:
            queued += (
                enqueue(
                    session,
                    "customer_link",
                    {"message_id": str(message_id)},
                    dedupe_key=str(message_id),
                )
                is not None
            )
    print(f"queued {queued} of {len(ids)} messages; the worker will link them")
    return 0


if __name__ == "__main__":
    sys.exit(main())
