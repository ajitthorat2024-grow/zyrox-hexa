"""The invented customer database `demo_customers` (ADR-0019), standing in for a client's system.

It lives on the local compose Postgres, apart from the platform tables, and nothing in the platform
references it. The role `demo_reader` can only select: no superuser, no create, no write, and its
sessions default to read-only. The admin connection is passed in by the seed script and is never
used by app code. The reader's connection string is written under the git-ignored secrets folder
and only its path is ever printed.
"""

import secrets
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb

from zyrox.common.config import get_settings
from zyrox.synthetic.rng import SEED
from zyrox.synthetic.world import SenderOverlay, World, build_world, with_senders

DATABASE = "demo_customers"
SCHEMA = "retail"
READER = "demo_reader"
OWNER = "demo_owner"
SECRET_NAME = "demo-customers-reader"  # noqa: S105  (a file name, not a secret)
ROOT = Path(__file__).resolve().parents[3]

DISPLAY_NAME = "Demo customer database"
# Which table and column holds what, for `customer_sources.mapping` (names only, no values).
DEMO_MAPPING: dict[str, Any] = {
    "schema": SCHEMA,
    "customers": {
        "table": "customers",
        "key": "customer_key",
        "email": "email",
        "phone": "phone",
        "name": "name",
    },
    "orders": {
        "table": "orders",
        "key": "order_id",
        "customer": "customer_key",
        "status": "status",
        "total": "total",
        "currency": "currency",
    },
    "refunds": {
        "table": "refunds",
        "key": "refund_id",
        "order": "order_id",
        "amount": "amount",
        "currency": "currency",
        "status": "status",
        "requested_at": "requested_at",
        "expected_by": "expected_by",
    },
}

TABLES = """
create table customers (
    customer_key text primary key, name text not null, email text not null, phone text not null,
    city text not null, tier text not null, created_at timestamptz not null);
create table orders (
    order_id text primary key, customer_key text not null references customers,
    placed_at timestamptz not null, status text not null, total numeric(12,2) not null,
    currency char(3) not null, items jsonb not null);
create table refunds (
    refund_id text primary key, order_id text not null references orders,
    amount numeric(12,2) not null, currency char(3) not null, status text not null,
    requested_at timestamptz not null, expected_by timestamptz not null);
"""


def secret_path() -> Path:
    return ROOT / get_settings().secrets_dir / SECRET_NAME


def reader_dsn_reference() -> str:
    """Where the reader's connection string is kept (a `file:` path, never the value)."""
    return f"file:{SECRET_NAME}"


def _reader_password(path: Path) -> str:
    if path.is_file():
        known = conninfo_to_dict(path.read_text(encoding="utf-8").strip()).get("password")
        if known:
            return str(known)
    return secrets.token_urlsafe(24)


def _ddl(conn: psycopg.Connection, *parts: str | sql.Composable) -> None:
    """Run one statement made of fixed text plus quoted identifiers or literals."""
    pieces = [sql.SQL(p) if isinstance(p, str) else p for p in parts]
    conn.execute(sql.Composed(pieces))


def _ensure_roles(admin: psycopg.Connection, password: str) -> None:
    owner, reader = sql.Identifier(OWNER), sql.Identifier(READER)
    if not admin.execute("select 1 from pg_roles where rolname = %s", (OWNER,)).fetchone():
        _ddl(admin, "create role ", owner, " nologin nosuperuser")
    exists = admin.execute("select 1 from pg_roles where rolname = %s", (READER,)).fetchone()
    _ddl(
        admin,
        "alter role " if exists else "create role ",
        reader,
        " login nosuperuser nocreatedb nocreaterole noinherit password ",
        sql.Literal(password),
    )
    _ddl(admin, "alter role ", reader, " set default_transaction_read_only = on")


def _load(db: psycopg.Connection, world: World) -> None:
    owner, schema = sql.Identifier(OWNER), sql.Identifier(SCHEMA)
    _ddl(db, "drop schema if exists ", schema, " cascade")
    _ddl(db, "create schema ", schema, " authorization ", owner)
    _ddl(db, "set local role ", owner)
    _ddl(db, "set local search_path to ", schema)
    db.execute(TABLES)
    with db.cursor() as cur:
        cur.executemany(
            "insert into customers values (%s, %s, %s, %s, %s, %s, %s)",
            [
                (c.key, c.name, c.email, c.phone, c.city, c.tier, c.created_at)
                for c in world.customers
            ],
        )
        cur.executemany(
            "insert into orders values (%s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    o.order_id,
                    o.customer_key,
                    o.placed_at,
                    o.status,
                    o.total,
                    o.currency,
                    Jsonb([{"name": n, "qty": q} for n, q in o.items]),
                )
                for o in world.orders
            ],
        )
        cur.executemany(
            "insert into refunds values (%s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    r.refund_id,
                    r.order_id,
                    r.amount,
                    r.currency,
                    r.status,
                    r.requested_at,
                    r.expected_by,
                )
                for r in world.refunds
            ],
        )
    db.execute("reset role")
    reader = sql.Identifier(READER)
    _ddl(db, "grant usage on schema ", schema, " to ", reader)
    _ddl(db, "grant select on all tables in schema ", schema, " to ", reader)


def _freshen(db: psycopg.Connection) -> None:
    """Demo only: each customer's latest refund that is not rejected becomes `approved`, due in a
    week, so the compose job can show a draft. Runs only inside the invented demo database."""
    name = db.execute("select current_database()").fetchone()
    if name is None or name[0] != DATABASE:
        raise ValueError("fresh_demo only changes the invented demo customers database")
    _ddl(db, "set local role ", sql.Identifier(OWNER))
    _ddl(db, "set local search_path to ", sql.Identifier(SCHEMA))
    db.execute(
        "update refunds set status = 'approved', expected_by = now() + interval '7 days'"
        " where refund_id in (select distinct on (o.customer_key) r.refund_id"
        " from refunds r join orders o using (order_id) where r.status <> 'rejected'"
        " order by o.customer_key, r.requested_at desc)"
    )
    db.execute("reset role")


def create_demo_customers(
    admin_dsn: str,
    seed: int = SEED,
    fresh_demo: bool = False,
    senders: Mapping[str, Sequence[str]] | None = None,
) -> SenderOverlay:
    """Create or refresh `demo_customers`; safe to run again. `admin_dsn` is a local superuser
    connection to the `postgres` database, used only here. `fresh_demo` also makes each customer's
    latest non-rejected refund approved, due in 7 days (only this invented database is changed).
    `senders` maps a sender address to the order ids it quotes; reserved-domain senders become
    customers (see `with_senders`). Returns counts only."""
    if fresh_demo and conninfo_to_dict(admin_dsn).get("dbname", "postgres") not in (
        "postgres",
        DATABASE,
    ):
        raise ValueError("fresh_demo needs the admin connection to the postgres database")
    world, overlay = with_senders(build_world(seed=seed), senders or {})
    path = secret_path()
    password = _reader_password(path)
    base = conninfo_to_dict(admin_dsn)
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        _ensure_roles(admin, password)
        if not admin.execute(
            "select 1 from pg_database where datname = %s", (DATABASE,)
        ).fetchone():
            _ddl(admin, "create database ", sql.Identifier(DATABASE))
        _ddl(admin, "revoke all on database ", sql.Identifier(DATABASE), " from public")
        _ddl(
            admin,
            "grant connect on database ",
            sql.Identifier(DATABASE),
            " to ",
            sql.Identifier(READER),
        )
    with psycopg.connect(make_conninfo(admin_dsn, dbname=DATABASE)) as db:
        db.execute("revoke create on schema public from public")
        _load(db, world)
        if fresh_demo:
            _freshen(db)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        make_conninfo(
            host=base.get("host"),
            port=base.get("port"),
            user=READER,
            password=password,
            dbname=DATABASE,
        )
        + "\n",
        encoding="utf-8",
    )
    path.chmod(0o600)
    return overlay
