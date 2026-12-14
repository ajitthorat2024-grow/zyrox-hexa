"""Queue the `compose` job for mail that is already linked: `python -m scripts.enqueue_compose`.

For one tenant, every message linked to a verified customer record with intent REFUND_STATUS,
ORDER_STATUS or DELIVERY_ISSUE and no review item yet gets a `compose` job. Safe to run again (a
job already waiting is not added twice). Prints counts only. Local development only.
"""

import argparse
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from zyrox.common.config import get_settings
from zyrox.common.db import make_engine, tenant_session
from zyrox.compose.service import COMPOSE_INTENTS
from zyrox.queue import enqueue

_FIND = text(
    "select m.id from inbound_messages m"
    " join classifications c on c.inbound_message_id = m.id"
    " join customer_links l on l.message_id = m.id"
    " where l.owner_verified and c.intent = any(:intents)"
    " and not exists (select 1 from review_items r where r.inbound_message_id = m.id)"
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
        ids = session.execute(_FIND, {"intents": list(COMPOSE_INTENTS)}).scalars().all()
        for message_id in ids:
            queued += (
                enqueue(
                    session, "compose", {"message_id": str(message_id)}, dedupe_key=str(message_id)
                )
                is not None
            )
    print(f"queued {queued} of {len(ids)} messages; the worker will write the drafts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
