"""Build the invented demo company (ADR-0019). Local development only.

`python -m scripts.seed_synthetic customers` creates and fills the `demo_customers` database and
prints the path of the read-only reader's secret file. `generate` writes the labels file and a
summary (counts only) for the invented mail.
Refuses to run unless ENVIRONMENT is `local`. Prints counts and paths, never mail or secrets.
"""

import argparse
import json
import os
import sys
from uuid import UUID

from zyrox.synthetic.rng import SEED

LOCAL = "local"


def _seed_customer_source(tenant_id: UUID) -> None:
    """Add (or repair) the demo tenant's `customer_sources` row. The status is left as it is."""
    import json

    from sqlalchemy import text

    from zyrox.common.db import make_engine, tenant_session
    from zyrox.synthetic import customer_db

    values = {
        "t": tenant_id,
        "n": customer_db.DISPLAY_NAME,
        "s": customer_db.reader_dsn_reference(),
        "m": json.dumps(customer_db.DEMO_MAPPING),
    }
    with tenant_session(make_engine(), tenant_id) as session:
        known = session.execute(
            text("select id from customer_sources where tenant_id = :t and display_name = :n"),
            values,
        ).first()
        if known is None:
            session.execute(
                text(
                    "insert into customer_sources (tenant_id, type, display_name, secret_ref,"
                    " mapping) values (:t, 'postgres', :n, :s, cast(:m as jsonb))"
                ),
                values,
            )
        else:
            session.execute(
                text(
                    "update customer_sources set type = 'postgres', secret_ref = :s,"
                    " mapping = cast(:m as jsonb), updated_at = now() where id = :i"
                ),
                {**values, "i": known[0]},
            )


def _verify_customer_source(tenant_id: UUID) -> bool:
    """Run the same read-only checks as the dashboard's Test button and record the result."""
    from sqlalchemy import text

    from zyrox.common.audit import record_system_event
    from zyrox.common.db import make_engine, tenant_session
    from zyrox.customer.checks import CHECKS, run_checks
    from zyrox.customer.connector import CustomerConnector, SourceConfig, open_connector
    from zyrox.synthetic import customer_db

    engine = make_engine()
    with tenant_session(engine, tenant_id) as session:
        row = session.execute(
            text(
                "select id, type, secret_ref, mapping from customer_sources"
                " where tenant_id = :t and display_name = :n"
            ),
            {"t": tenant_id, "n": customer_db.DISPLAY_NAME},
        ).one()
    checks = dict.fromkeys(CHECKS, False)
    count: int | None = None
    connector: CustomerConnector | None = None
    try:
        connector = open_connector(
            SourceConfig(type=row.type, secret_ref=row.secret_ref, mapping=row.mapping)
        )
        checks, count = run_checks(connector)
    except Exception as error:  # secret missing, bad mapping, unreachable: a result, not a crash
        print(f"customer source check could not run ({type(error).__name__})", file=sys.stderr)
    finally:
        if connector is not None:
            connector.close()
    ok = all(checks.values())
    with tenant_session(engine, tenant_id) as session:
        session.execute(
            text(
                "update customer_sources set status = :st, updated_at = now(),"
                " customer_count = case when :ok then cast(:n as bigint) else customer_count end,"
                " last_sync_at = case when :ok then now() else last_sync_at end,"
                " readonly_verified_at = case when :ok then now()"
                " when :unsafe then null else readonly_verified_at end where id = :i"
            ),
            {
                "st": "active" if ok else "failed",
                "ok": ok,
                "n": count,
                "unsafe": checks["connect"] and not checks["read_only"],
                "i": row.id,
            },
        )
        record_system_event(
            session,
            tenant_id,
            "customer_source.tested",
            "ok" if ok else "failed",
            "customer_source",
            str(row.id),
            {"checks": checks},
        )
    return ok


def _sender_orders(tenant_id: UUID) -> dict[str, list[str]]:
    """Each sender address (lower-cased) with the order ids quoted in its mail. Kept in memory."""
    from sqlalchemy import text

    from zyrox.common.db import make_engine, tenant_session

    found: dict[str, list[str]] = {}
    with tenant_session(make_engine(), tenant_id) as session:
        rows = session.execute(
            text(
                "select lower(m.from_addr), c.entities from inbound_messages m"
                " left join classifications c on c.inbound_message_id = m.id"
            )
        ).all()
    for address, entities in rows:
        ids = found.setdefault(str(address), [])
        for entity in entities or []:
            if entity.get("type") == "order_id" and entity.get("value"):
                ids.append(str(entity["value"]))
    return found


def _customers(args: argparse.Namespace) -> int:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    from scripts import pg_admin
    from zyrox.common.config import get_settings
    from zyrox.synthetic import customer_db
    from zyrox.synthetic.world import build_world

    url = make_url(get_settings().migration_database_url.get_secret_value())
    with create_engine(url).connect() as owner:  # only finds the tenant's id
        tenant = owner.execute(
            text("select id from tenants where name = :n"), {"n": args.tenant}
        ).scalar()
    if tenant is None:
        print("No such tenant.", file=sys.stderr)
        return 1
    overlay = customer_db.create_demo_customers(
        pg_admin.conninfo(url.host or "127.0.0.1", url.port or 5432, "postgres"),
        seed=args.seed,
        fresh_demo=args.fresh_demo,
        senders=_sender_orders(tenant) if args.match_mail else None,
    )
    _seed_customer_source(tenant)
    world = build_world(seed=args.seed)
    print(
        f"demo_customers ready: {len(world.customers) + overlay.customers} customers,"
        f" {len(world.orders)} orders, {len(world.refunds)} refunds"
    )
    if args.match_mail:
        print(
            f"senders matched: {overlay.customers}, skipped (not reserved):"
            f" {overlay.skipped_not_reserved}, skipped (already a customer):"
            f" {overlay.skipped_already_customer}, orders moved: {overlay.orders_moved}"
        )
    print(f"reader secret: {customer_db.reader_dsn_reference()}")
    if not args.fresh_demo:
        print("customer source saved for the tenant (status unchanged; a new one starts pending)")
        return 0
    verified = _verify_customer_source(tenant)
    print(f"customer source: {'active' if verified else 'failed'}")
    return 0 if verified else 1


def _generate(args: argparse.Namespace) -> int:
    from collections import Counter
    from pathlib import Path

    from zyrox.synthetic.emails import generate
    from zyrox.synthetic.labels import labels_for, write_labels
    from zyrox.synthetic.world import build_world

    emails = generate(build_world(seed=args.seed), count=args.count, seed=args.seed)
    labels = labels_for(emails)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    write_labels(out / "labels.jsonl", labels)
    summary = {
        "total": len(labels),
        "spam": sum(e.is_spam for e in emails),
        "with_pdf": sum(bool(e.attachments) for e in emails),
        "topics": dict(sorted(Counter(lb.topic for lb in labels if lb.topic).items())),
        "intents": dict(sorted(Counter(lb.intent for lb in labels if lb.intent).items())),
        "split": dict(sorted(Counter(lb.split for lb in labels if lb.kind == "support").items())),
    }
    (out / "summary.json").write_text(
        json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(
        f"{summary['total']} emails ({summary['spam']} spam, {summary['with_pdf']} with a PDF);"
        f" labels and summary written to {out}"
    )
    return 0


def _load_labels(args: argparse.Namespace) -> int:
    from pathlib import Path

    from sqlalchemy import create_engine, text

    from zyrox.common.config import get_settings
    from zyrox.common.db import make_engine, tenant_session
    from zyrox.synthetic.labels import read_labels
    from zyrox.synthetic.load import load_labels

    path = Path(args.labels)
    if not path.exists():
        print(f"No labels file at {path}. Run `generate` first.", file=sys.stderr)
        return 1
    # Same lookup as scripts.classify_eval: the owner connection only finds the tenant's id.
    with create_engine(get_settings().migration_database_url.get_secret_value()).connect() as owner:
        tenant = owner.execute(
            text("select id from tenants where name = :n"), {"n": args.tenant}
        ).scalar()
    if tenant is None:
        print("No such tenant.", file=sys.stderr)
        return 1
    with tenant_session(make_engine(), tenant) as session:
        report = load_labels(session, read_labels(path))
    print(
        f"loaded {report.loaded}, not yet classified {report.not_yet_classified},"
        f" spam {report.spam}, unknown {report.unknown}"
    )
    return 0


def _report(args: argparse.Namespace) -> int:
    from pathlib import Path

    from sqlalchemy import create_engine, text

    from zyrox.common.config import get_settings
    from zyrox.common.db import make_engine, tenant_session
    from zyrox.synthetic import report
    from zyrox.synthetic.emails import generate
    from zyrox.synthetic.labels import labels_for, read_labels
    from zyrox.synthetic.world import build_world

    emails = generate(build_world(seed=args.seed), count=args.count, seed=args.seed)
    labels_path = Path(args.labels)
    labels = read_labels(labels_path) if labels_path.exists() else labels_for(emails)
    with create_engine(get_settings().migration_database_url.get_secret_value()).connect() as owner:
        tenant = owner.execute(
            text("select id from tenants where name = :n"), {"n": args.tenant}
        ).scalar()
    if tenant is None:
        print("No such tenant.", file=sys.stderr)
        return 1
    with tenant_session(make_engine(), tenant) as session:
        found, fixes = report.fetch_pipeline(session, [lb.message_id for lb in labels])
    rows = report.build_rows(emails, labels, found, fixes)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report.write_csv(out / "label-report.csv", rows)
    report.write_markdown(out / "label-report.md", rows)
    waiting = sum(r["status"] == report.NOT_INGESTED for r in rows)
    print(f"{len(rows)} mails ({waiting} not ingested yet); report written to {out}")
    print(f"  {out / 'label-report.csv'}\n  {out / 'label-report.md'}")
    return 0


def _import_gmail(args: argparse.Namespace) -> int:
    from scripts import synthetic_gmail
    from zyrox.synthetic.emails import generate
    from zyrox.synthetic.world import build_world

    emails = generate(build_world())
    return int(
        synthetic_gmail.run_import(
            address=args.address,
            limit=args.limit,
            dry_run=args.dry_run,
            emails=emails,
            **synthetic_gmail.real_wiring(),
        )
    )


def main(argv: list[str] | None = None) -> int:
    environment = os.environ.get("ENVIRONMENT", LOCAL).strip().lower()
    if environment != LOCAL:
        print(
            "Refusing: this tool runs only on a local machine (ENVIRONMENT=local).", file=sys.stderr
        )
        return 1
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    customers = commands.add_parser("customers", help="create the demo_customers database")
    customers.add_argument("--seed", type=int, default=SEED)
    customers.add_argument("--tenant", default="Demo Retail")
    customers.add_argument(
        "--fresh-demo",
        action="store_true",
        help="make each customer's latest refund approved, due in 7 days (demo database only)",
    )
    customers.add_argument(
        "--match-mail",
        action="store_true",
        help="add one demo customer per reserved-domain mail sender, with the orders it quotes",
    )
    customers.set_defaults(run=_customers)
    generate = commands.add_parser("generate", help="write the labels file")
    generate.add_argument("--seed", type=int, default=SEED)
    generate.add_argument("--count", type=int, default=800)
    generate.add_argument("--out", default="local-mail/synthetic")
    generate.set_defaults(run=_generate)
    load = commands.add_parser("load-labels", help="put the labels into the tenant's corrections")
    load.add_argument("--tenant", default="Demo Retail")
    load.add_argument("--labels", default="local-mail/synthetic/labels.jsonl")
    load.set_defaults(run=_load_labels)
    rep = commands.add_parser("report", help="write a per-mail label report (csv and md)")
    rep.add_argument("--seed", type=int, default=SEED)
    rep.add_argument("--count", type=int, default=800)
    rep.add_argument("--tenant", default="Demo Retail")
    rep.add_argument("--labels", default="local-mail/synthetic/labels.jsonl")
    rep.add_argument("--out", default="local-mail/synthetic")
    rep.set_defaults(run=_report)
    imp = commands.add_parser(
        "import-gmail", help="put the invented mail into the demo Gmail inbox"
    )
    imp.add_argument("--address", default=os.environ.get("SYNTHETIC_GMAIL_ADDRESS"), required=False)
    imp.add_argument("--limit", type=int, default=None)
    imp.add_argument("--dry-run", action="store_true")
    imp.set_defaults(run=_import_gmail)
    args = parser.parse_args(argv)
    if args.command == "import-gmail" and not args.address:
        parser.error("--address (or SYNTHETIC_GMAIL_ADDRESS) is required")
    return int(args.run(args))


if __name__ == "__main__":
    raise SystemExit(main())
