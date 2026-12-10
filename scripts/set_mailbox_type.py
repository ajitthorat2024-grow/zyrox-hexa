"""Set a mailbox to `company` or `personal` (local development only):
`python -m scripts.set_mailbox_type --address you@gmail.com --type personal`.

The type picks the mailbox's topics and intents (ADR-0016). It is a person's choice, never the
model's. Writes an audit event. Mail already classified keeps its answer; `scripts.reclassify`
classifies it again under the new type. Refuses to run outside `ENVIRONMENT=local`.
"""

import argparse
import sys

from sqlalchemy import create_engine, text

from zyrox.classify.topics import MAILBOX_TYPES
from zyrox.common.config import get_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", required=True, help="the mailbox's address")
    parser.add_argument("--type", dest="kind", choices=MAILBOX_TYPES, required=True)
    args = parser.parse_args(argv)
    settings = get_settings()
    if settings.environment != "local":
        print("Refusing: this is a local development tool.", file=sys.stderr)
        return 1
    engine = create_engine(settings.migration_database_url.get_secret_value())
    with engine.begin() as c:
        rows = c.execute(
            text(
                "update channel_accounts set mailbox_type = :k where address = :a"
                " returning id, tenant_id"
            ),
            {"k": args.kind, "a": args.address},
        ).all()
        for account_id, tenant_id in rows:
            c.execute(
                text(
                    "insert into audit_events (tenant_id, actor_kind, action, result, subject_type,"
                    " subject_id, detail) values (:t, 'system', 'mailbox.type_set', 'ok',"
                    " 'channel_account', :s, jsonb_build_object('mailbox_type', cast(:k as text)))"
                ),
                {"t": tenant_id, "s": str(account_id), "k": args.kind},
            )
    print(f"{len(rows)} mailbox(es) set to {args.kind}")
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())
