"""SYN1a: the demo_customers database, its read-only role, and that it stays apart."""

from collections.abc import Iterator
from decimal import Decimal

import psycopg
import pytest
from psycopg import errors
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from scripts import pg_admin
from zyrox.common.config import get_settings
from zyrox.synthetic import customer_db
from zyrox.synthetic.world import build_world

SEED = 4242


def server() -> tuple[str, int]:
    url = make_url(get_settings().migration_database_url.get_secret_value())
    return url.host or "127.0.0.1", url.port or 5432


def admin_dsn(database: str = "demo_customers") -> str:
    host, port = server()
    return pg_admin.conninfo(host, port, database)


def read_secret() -> str:
    reference = customer_db.reader_dsn_reference()
    from pathlib import Path

    return Path(reference.removeprefix("file:")).read_text(encoding="utf-8").strip()


def count(dsn: str, table: str) -> int:
    with psycopg.connect(dsn) as db:
        row = db.execute(f"select count(*) from retail.{table}").fetchone()  # noqa: S608
    assert row is not None
    return int(row[0])


@pytest.fixture(scope="module")
def loaded(owner_engine: Engine) -> Iterator[None]:
    try:
        customer_db.create_demo_customers(admin_dsn("postgres"), seed=SEED)
    except psycopg.OperationalError as error:
        pytest.skip(f"cannot create the demo database: {type(error).__name__}")
    yield


def test_row_counts_match_the_world(loaded: None) -> None:
    world = build_world(seed=SEED)
    dsn = read_secret()
    assert count(dsn, "customers") == len(world.customers)
    assert count(dsn, "orders") == len(world.orders)
    assert count(dsn, "refunds") == len(world.refunds)


def test_the_reader_can_select(loaded: None) -> None:
    with psycopg.connect(read_secret()) as db:
        row = db.execute("select order_id, total, currency from retail.orders limit 1").fetchone()
    assert row is not None
    assert row[2] == "INR"


@pytest.mark.parametrize(
    "statement",
    [
        "insert into retail.customers (customer_key, name, email, phone, city, tier, created_at)"
        " values ('x','x','x@example.test','1','x','x', now())",
        "update retail.orders set status = 'cancelled'",
        "delete from retail.refunds",
        "create table retail.sneaky (id int)",
        "create table public.sneaky (id int)",
        "drop table retail.orders",
        "truncate retail.customers",
    ],
)
def test_the_reader_cannot_write_or_change_anything(loaded: None, statement: str) -> None:
    before = count(read_secret(), "orders")
    with (
        psycopg.connect(read_secret(), autocommit=True) as db,
        pytest.raises((errors.InsufficientPrivilege, errors.ReadOnlySqlTransaction)),
    ):
        db.execute(statement)
    assert count(read_secret(), "orders") == before


def test_the_reader_cannot_switch_read_only_off(loaded: None) -> None:
    with psycopg.connect(read_secret(), autocommit=True) as db:
        db.execute("set default_transaction_read_only = off")
        with pytest.raises((errors.InsufficientPrivilege, errors.ReadOnlySqlTransaction)):
            db.execute("delete from retail.refunds")


def test_the_reader_role_is_not_a_superuser_and_cannot_create(loaded: None) -> None:
    with psycopg.connect(admin_dsn()) as db:
        row = db.execute(
            "select rolsuper, rolcreatedb, rolcreaterole from pg_roles where rolname='demo_reader'"
        ).fetchone()
        assert row == (False, False, False)
        can_create = db.execute(
            "select has_schema_privilege('demo_reader','retail','CREATE'),"
            " has_database_privilege('demo_reader','demo_customers','CREATE')"
        ).fetchone()
    assert can_create == (False, False)


def test_running_customers_again_leaves_the_same_rows(loaded: None) -> None:
    def snapshot() -> list[tuple[object, ...]]:
        with psycopg.connect(read_secret()) as db:
            return db.execute(
                "select refund_id, order_id, amount, status from retail.refunds order by 1"
            ).fetchall()

    first = snapshot()
    customer_db.create_demo_customers(admin_dsn("postgres"), seed=SEED)
    assert snapshot() == first
    assert count(read_secret(), "customers") == len(build_world(seed=SEED).customers)


def test_loaded_orders_match_the_world_to_the_cent(loaded: None) -> None:
    world = build_world(seed=SEED)
    with psycopg.connect(read_secret()) as db:
        rows: dict[str, Decimal] = dict(
            db.execute("select order_id, total from retail.orders").fetchall()
        )
    assert rows == {o.order_id: o.total for o in world.orders}


def test_the_platform_database_has_no_retail_schema(owner_engine: Engine) -> None:
    with owner_engine.connect() as c:
        schemas = c.execute(
            text("select count(*) from information_schema.schemata where schema_name = 'retail'")
        ).scalar_one()
        links = c.execute(
            text(
                "select count(*) from information_schema.table_constraints tc"
                " join information_schema.constraint_column_usage u"
                "   on u.constraint_name = tc.constraint_name"
                " where tc.constraint_type = 'FOREIGN KEY' and u.table_schema = 'retail'"
            )
        ).scalar_one()
    assert schemas == 0
    assert links == 0


def test_the_app_role_cannot_reach_the_demo_database_by_default() -> None:
    assert make_url(get_settings().database_url.get_secret_value()).database != "demo_customers"
