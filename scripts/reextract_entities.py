"""Re-read order ids and amounts from stored mail text: `python -m scripts.reextract_entities`.

Regex only, no model. Replaces the `order_id` and `amount` entities of each classification with what
the current rules find in the stored text; other entities and every other column stay as they were.
`--reset-none-links` also deletes the useless `none` customer links so they are tried again.
Prints counts only. Local development only.
"""

import argparse
import json
import sys

from sqlalchemy import create_engine, text

from zyrox.classify.entities import extract
from zyrox.common.config import get_settings
from zyrox.common.db import make_engine, tenant_session
from zyrox.common.storage import ObjectStore

REPLACED = ("order_id", "amount")


def open_store() -> ObjectStore:
    return ObjectStore.from_settings(get_settings())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", default="Demo Retail", help="the tenant's name")
    parser.add_argument("--dry-run", action="store_true", help="count, write nothing")
    parser.add_argument("--reset-none-links", action="store_true", help="delete 'none' links")
    args = parser.parse_args(argv)
    settings = get_settings()
    if settings.environment != "local":
        print("Refusing: this is a local development tool (ENVIRONMENT=local).", file=sys.stderr)
        return 1
    owner = create_engine(settings.migration_database_url.get_secret_value())
    with owner.connect() as c:
        tenant = c.execute(
            text("select id from tenants where name = :n"), {"n": args.tenant}
        ).scalar()
    if tenant is None:
        print("No such tenant.", file=sys.stderr)
        return 1
    store = open_store()
    scanned = changed = reset = 0
    with tenant_session(make_engine(), tenant) as session:
        rows = session.execute(
            text(
                "select c.id, c.entities, m.text_ref from classifications c"
                " join inbound_messages m on m.id = c.inbound_message_id"
                " where m.text_ref is not null order by c.id"
            )
        ).all()
        for row in rows:
            scanned += 1
            body = str(json.loads(store.get(row.text_ref)).get("reply", ""))
            old = [e for e in (row.entities or []) if isinstance(e, dict)]
            kept = [e for e in old if e.get("type") not in REPLACED]
            new = kept + [{"type": e.type, "value": e.value} for e in extract(body)]
            if new == list(row.entities or []):
                continue
            changed += 1
            if not args.dry_run:
                session.execute(
                    text("update classifications set entities = cast(:e as jsonb) where id = :i"),
                    {"e": json.dumps(new), "i": row.id},
                )
        if args.reset_none_links:
            reset = int(
                session.execute(
                    text("select count(*) from customer_links where match_method = 'none'")
                ).scalar_one()
            )
            if not args.dry_run:
                session.execute(text("delete from customer_links where match_method = 'none'"))
    print(f"scanned {scanned}")
    print(f"changed {changed}")
    if args.reset_none_links:
        print(f"links reset {reset}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
