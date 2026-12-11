"""Build the invented demo company (ADR-0019). Local development only.

`python -m scripts.seed_synthetic customers` creates and fills the `demo_customers` database and
prints the path of the read-only reader's secret file. `generate` (emails and labels) comes later.
Refuses to run unless ENVIRONMENT is `local`. Prints counts and paths, never mail or secrets.
"""

import argparse
import os
import sys

from zyrox.synthetic.rng import SEED

LOCAL = "local"


def _customers(args: argparse.Namespace) -> int:
    from sqlalchemy.engine import make_url

    from scripts import pg_admin
    from zyrox.common.config import get_settings
    from zyrox.synthetic import customer_db
    from zyrox.synthetic.world import build_world

    url = make_url(get_settings().migration_database_url.get_secret_value())
    customer_db.create_demo_customers(
        pg_admin.conninfo(url.host or "127.0.0.1", url.port or 5432, "postgres"), seed=args.seed
    )
    world = build_world(seed=args.seed)
    print(
        f"demo_customers ready: {len(world.customers)} customers, {len(world.orders)} orders,"
        f" {len(world.refunds)} refunds"
    )
    print(f"reader secret: {customer_db.reader_dsn_reference()}")
    return 0


def _generate(args: argparse.Namespace) -> int:
    print("generate is not built yet (the emails come in the next part).", file=sys.stderr)
    return 2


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
    customers.set_defaults(run=_customers)
    generate = commands.add_parser("generate", help="write the labels file")
    generate.add_argument("--seed", type=int, default=SEED)
    generate.add_argument("--count", type=int, default=800)
    generate.add_argument("--out", default="local-mail/synthetic")
    generate.set_defaults(run=_generate)
    args = parser.parse_args(argv)
    return int(args.run(args))


if __name__ == "__main__":
    raise SystemExit(main())
