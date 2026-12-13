"""Classify a tenant's mail again: `python -m scripts.reclassify` (the worker does the work).

Drops the AI's earlier answer for every ready message and queues a `classify` job. Messages a
person has labelled (a correction or confirmation) are left alone, so a human label is never
overwritten. Prints counts only. Local development only.
"""

import argparse
import sys

from sqlalchemy import Engine, create_engine, text

from zyrox.classify.requeue import requeue, requeue_wrong
from zyrox.common.config import get_settings
from zyrox.common.db import make_engine, tenant_session


def _only_unreachable(owner: Engine, name: str, *, dry_run: bool) -> int:
    with owner.connect() as c:
        tenant = c.execute(text("select id from tenants where name = :n"), {"n": name}).scalar()
    if tenant is None:
        print("No such tenant.", file=sys.stderr)
        return 1
    with tenant_session(make_engine(), tenant) as session:
        result = requeue(session, tenant, dry_run=dry_run)
    total = result.model_unavailable + result.never_classified
    verb = "would queue" if dry_run else "queued"
    print(
        f"{verb} {total} ({result.model_unavailable} were model-unavailable,"
        f" {result.never_classified} never classified)"
    )
    return 0


def _wrong_only(owner: Engine, name: str, *, dry_run: bool) -> int:
    with owner.connect() as c:
        tenant = c.execute(text("select id from tenants where name = :n"), {"n": name}).scalar()
    if tenant is None:
        print("No such tenant.", file=sys.stderr)
        return 1
    with tenant_session(make_engine(), tenant) as session:
        result = requeue_wrong(session, tenant, dry_run=dry_run)
    print(f"{'would queue' if dry_run else 'queued'} {result.queued}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", default="Acme Retail", help="the tenant's name")
    parser.add_argument(
        "--only-unreachable",
        action="store_true",
        help="only mail the AI never answered (model could not be reached, or never classified)",
    )
    parser.add_argument(
        "--prompt-affected",
        action="store_true",
        help="with --wrong-only: mail the prompt may have changed",
    )
    parser.add_argument(
        "--wrong-only",
        action="store_true",
        help="with --prompt-affected: only AI-answered mail whose topic differs from its"
        " synthetic label",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="with --only-unreachable or --prompt-affected --wrong-only: count, write nothing",
    )
    args = parser.parse_args(argv)
    settings = get_settings()
    if settings.environment != "local":
        print("Refusing: this is a local development tool.", file=sys.stderr)
        return 1
    if args.prompt_affected != args.wrong_only:
        print("--prompt-affected and --wrong-only only work together.", file=sys.stderr)
        return 1
    if args.prompt_affected and args.only_unreachable:
        print(
            "--prompt-affected --wrong-only cannot be combined with --only-unreachable.",
            file=sys.stderr,
        )
        return 1
    if args.dry_run and not (args.only_unreachable or args.prompt_affected):
        print(
            "--dry-run needs --only-unreachable or --prompt-affected --wrong-only.", file=sys.stderr
        )
        return 1
    engine = create_engine(settings.migration_database_url.get_secret_value())
    if args.prompt_affected:
        return _wrong_only(engine, args.tenant, dry_run=args.dry_run)
    if args.only_unreachable:
        return _only_unreachable(engine, args.tenant, dry_run=args.dry_run)
    with engine.begin() as c:
        tenant = c.execute(
            text("select id from tenants where name = :n"), {"n": args.tenant}
        ).scalar()
        if tenant is None:
            print("No such tenant.", file=sys.stderr)
            return 1
        ids = (
            c.execute(
                text(
                    "select m.id from inbound_messages m where m.tenant_id = :t"
                    " and m.state = 'ready' and not exists"
                    " (select 1 from corrections k where k.inbound_message_id = m.id)"
                ),
                {"t": tenant},
            )
            .scalars()
            .all()
        )
        for message in ids:
            c.execute(
                text("delete from classifications where inbound_message_id = :m"), {"m": message}
            )
            c.execute(
                text(
                    "insert into jobs (tenant_id, kind, payload, dedupe_key) values"
                    " (:t, 'classify', jsonb_build_object('message_id', cast(:m as text)), :m)"
                    " on conflict do nothing"
                ),
                {"t": tenant, "m": str(message)},
            )
    print(f"queued {len(ids)} messages; the worker will classify them")
    return 0


if __name__ == "__main__":
    sys.exit(main())
