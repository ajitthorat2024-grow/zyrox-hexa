"""M4.5a: the read-only Postgres connector and its proof, against the invented demo database.

Interface assumed (the coder must match, or tell QA): `zyrox.customer.connector` has
`SourceConfig(type="postgres", secret_ref=str, mapping=dict)`, `open_connector(config)`,
`ReadOnlyViolation`, and the `CustomerConnector` methods in the plan. A bad mapping raises a
`ValueError` (a pydantic `ValidationError` is one) before any query is sent.
"""

import logging
import re
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from sqlalchemy import Engine
from sqlalchemy.engine import make_url

from scripts import pg_admin
from tests.integration.customer_helpers import DEMO_MAPPING, DEMO_SECRET_REF
from zyrox.common.config import get_settings
from zyrox.common.secrets import resolve, store_secret
from zyrox.customer.connector import (
    CustomerConnector,
    ReadOnlyViolation,
    SourceConfig,
    open_connector,
)
from zyrox.synthetic import customer_db
from zyrox.synthetic.world import build_world

SEED = 4242
WORLD = build_world(seed=SEED)


def server() -> tuple[str, int]:
    url = make_url(get_settings().migration_database_url.get_secret_value())
    return url.host or "127.0.0.1", url.port or 5432


def admin_dsn(database: str = "demo_customers") -> str:
    host, port = server()
    return pg_admin.conninfo(host, port, database)


def config(
    secret_ref: str = DEMO_SECRET_REF, mapping: dict[str, Any] | None = None
) -> SourceConfig:
    return SourceConfig(type="postgres", secret_ref=secret_ref, mapping=mapping or DEMO_MAPPING)


@pytest.fixture(scope="module")
def loaded(owner_engine: Engine) -> Iterator[None]:
    try:
        customer_db.create_demo_customers(admin_dsn("postgres"), seed=SEED)
    except psycopg.OperationalError as error:
        pytest.skip(f"cannot create the demo database: {type(error).__name__}")
    yield


@pytest.fixture
def connector(loaded: None) -> Iterator[CustomerConnector]:
    opened = open_connector(config())
    yield opened
    opened.close()


def a_customer_with_a_refund() -> tuple[Any, Any, Any]:
    owners = {c.key: c for c in WORLD.customers}
    orders = {o.order_id: o for o in WORLD.orders}
    refund = WORLD.refunds[0]
    order = orders[refund.order_id]
    return owners[order.customer_key], order, refund


# ---- the reference to the reader's secret ------------------------------------------------


def test_the_reader_reference_is_the_name_the_platform_can_resolve() -> None:
    assert customer_db.reader_dsn_reference() == "file:demo-customers-reader"


def test_the_platform_resolves_the_reader_reference(loaded: None) -> None:
    stored = customer_db.secret_path().read_text(encoding="utf-8").strip()
    assert resolve(customer_db.reader_dsn_reference()) == stored


def test_the_reference_holds_no_password_and_no_path() -> None:
    reference = customer_db.reader_dsn_reference()
    assert "password" not in reference.lower()
    assert "@" not in reference
    assert "/" not in reference
    assert "\\" not in reference


# ---- lookups -----------------------------------------------------------------------------


def test_find_by_email_is_exact_and_ignores_case(connector: CustomerConnector) -> None:
    customer = WORLD.customers[0]
    for form in (customer.email, customer.email.upper()):
        found = connector.find_by_email(form)
        assert [r.ref for r in found] == [customer.key]
        assert found[0].email.lower() == customer.email.lower()
        assert found[0].name == customer.name


def test_find_by_email_does_not_match_a_part_of_an_address(connector: CustomerConnector) -> None:
    customer = WORLD.customers[0]
    assert connector.find_by_email(customer.email.split("@")[0]) == []
    assert connector.find_by_email("%" + customer.email[3:]) == []
    assert connector.find_by_email("nobody@nowhere.test") == []


@pytest.mark.parametrize(
    "value",
    [
        "x' or '1'='1",
        "'; drop table retail.customers; --",
        "a@example.test' union select customer_key, name, email, phone from retail.customers --",
        "%",
        "_",
    ],
)
def test_an_injection_string_in_the_sender_finds_nothing(
    connector: CustomerConnector, value: str
) -> None:
    assert connector.find_by_email(value) == []
    assert connector.find_by_phone(value) == []
    assert connector.find_by_order(value) is None
    assert connector.orders_for(value) == []
    assert connector.refunds_for_order(value) == []
    assert connector.customer_count() == len(WORLD.customers)


def test_find_by_phone_compares_digits_only(connector: CustomerConnector) -> None:
    customer = WORLD.customers[0]
    digits = re.sub(r"\D", "", customer.phone)
    for form in (customer.phone, digits, digits[-10:], f"+{digits}"):
        assert [r.ref for r in connector.find_by_phone(form)] == [customer.key], form
    assert connector.find_by_phone("0000000000") == []


def test_find_by_order_returns_the_owner_and_the_order(connector: CustomerConnector) -> None:
    customer, order, _ = a_customer_with_a_refund()
    found = connector.find_by_order(order.order_id)
    assert found is not None
    owner, record = found
    assert owner.ref == customer.key
    assert (record.order_id, record.status, record.total, record.currency) == (
        order.order_id,
        order.status,
        order.total,
        order.currency,
    )
    assert isinstance(record.total, Decimal)


def test_an_order_that_does_not_exist_is_none(connector: CustomerConnector) -> None:
    assert connector.find_by_order("ORD-DOES-NOT-EXIST") is None


def test_orders_for_a_customer_are_theirs_and_at_most_five(connector: CustomerConnector) -> None:
    customer, _order, _ = a_customer_with_a_refund()
    mine = {o.order_id for o in WORLD.orders if o.customer_key == customer.key}
    got = connector.orders_for(customer.key)
    assert 1 <= len(got) <= 5
    assert {o.order_id for o in got} <= mine
    assert connector.orders_for("NO-SUCH-CUSTOMER") == []


def test_refunds_for_an_order_keep_the_amount_to_the_cent(connector: CustomerConnector) -> None:
    _, order, refund = a_customer_with_a_refund()
    got = {r.refund_id: r for r in connector.refunds_for_order(order.order_id)}
    assert refund.refund_id in got
    row = got[refund.refund_id]
    assert (row.order_id, row.amount, row.currency, row.status) == (
        order.order_id,
        refund.amount,
        refund.currency,
        refund.status,
    )
    assert isinstance(row.amount, Decimal)
    assert row.requested_at.tzinfo is not None


def test_the_customer_count_matches_the_database(connector: CustomerConnector) -> None:
    assert connector.customer_count() == len(WORLD.customers)


def test_a_missing_secret_is_an_error_that_says_nothing_of_the_value(loaded: None) -> None:
    from zyrox.common.secrets import SecretUnavailable

    with pytest.raises(SecretUnavailable) as caught:
        open_connector(config(secret_ref=f"file:no-such-{uuid4().hex[:8]}")).customer_count()
    assert "password" not in str(caught.value).lower()


# ---- the read-only proof -----------------------------------------------------------------


def test_prove_read_only_passes_for_the_demo_reader(connector: CustomerConnector) -> None:
    connector.prove_read_only()


def test_proving_writes_nothing(connector: CustomerConnector) -> None:
    def total() -> int:
        with psycopg.connect(admin_dsn()) as db:
            row = db.execute(
                "select (select count(*) from retail.customers) + (select count(*) from"
                " retail.orders) + (select count(*) from retail.refunds)"
            ).fetchone()
        assert row is not None
        return int(row[0])

    before = total()
    connector.prove_read_only()
    connector.find_by_email("someone@example.test")
    assert total() == before


@pytest.fixture
def throwaway_roles(loaded: None) -> Iterator[dict[str, str]]:
    """Extra roles made through the local superuser, each with one flaw. Returns secret refs."""
    host, port = server()
    suffix = uuid4().hex[:8]
    flaws = {
        "writer": "grant select, insert on retail.customers to {r}",
        "updater": "grant select, update on retail.orders to {r}",
        "deleter": "grant select, delete on retail.refunds to {r}",
        "truncator": "grant select, truncate on retail.customers to {r}",
        "creator": "grant create on schema retail to {r}",
    }
    made: list[tuple[str, str]] = []
    refs: dict[str, str] = {}
    try:
        with psycopg.connect(admin_dsn(), autocommit=True) as admin:
            for kind, grant in [*flaws.items(), ("super", ""), ("createdb", "")]:
                role = f"qa_{kind}_{suffix}"
                password = uuid4().hex
                extra = {"super": " superuser", "createdb": " createdb"}.get(kind, "")
                admin.execute(
                    sql.SQL("create role {} login password {}").format(
                        sql.Identifier(role), sql.Literal(password)
                    )
                    + sql.SQL(extra)
                )
                admin.execute(
                    sql.SQL("grant connect on database demo_customers to {}").format(
                        sql.Identifier(role)
                    )
                )
                admin.execute(
                    sql.SQL("grant usage on schema retail to {}").format(sql.Identifier(role))
                )
                admin.execute(
                    sql.SQL("grant select on all tables in schema retail to {}").format(
                        sql.Identifier(role)
                    )
                )
                if grant:
                    admin.execute(sql.SQL(grant.format(r="{}")).format(sql.Identifier(role)))
                made.append((kind, role))
                refs[kind] = store_secret(
                    f"qa-{role}",
                    make_conninfo(
                        host=host, port=port, user=role, password=password, dbname="demo_customers"
                    ),
                )
        yield refs
    finally:
        with psycopg.connect(admin_dsn(), autocommit=True) as admin:
            for _, role in made:
                admin.execute(sql.SQL("drop owned by {}").format(sql.Identifier(role)))
                admin.execute(sql.SQL("drop role if exists {}").format(sql.Identifier(role)))
        for ref in refs.values():
            (Path(get_settings().secrets_dir) / ref.removeprefix("file:")).unlink(missing_ok=True)


@pytest.mark.parametrize(
    "kind", ["writer", "updater", "deleter", "truncator", "creator", "super", "createdb"]
)
def test_prove_read_only_rejects_a_role_that_can_write_or_create(
    throwaway_roles: dict[str, str], kind: str
) -> None:
    opened = open_connector(config(secret_ref=throwaway_roles[kind]))
    try:
        with pytest.raises(ReadOnlyViolation):
            opened.prove_read_only()
    finally:
        opened.close()


def test_a_rejected_role_is_not_changed_by_the_proof(
    throwaway_roles: dict[str, str],
) -> None:
    opened = open_connector(config(secret_ref=throwaway_roles["writer"]))
    try:
        with pytest.raises(ReadOnlyViolation):
            opened.prove_read_only()
    finally:
        opened.close()
    with psycopg.connect(admin_dsn()) as db:
        n = db.execute("select count(*) from retail.customers").fetchone()
    assert n == (len(WORLD.customers),)


# ---- the mapping is checked before it is used -------------------------------------------


def with_change(path: tuple[str, ...], value: str) -> dict[str, Any]:
    import copy

    changed = copy.deepcopy(DEMO_MAPPING)
    node = changed
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return changed


BAD_IDENTIFIERS = [
    "customers; drop table x",
    'customers"; drop table retail.orders; --',
    "customers--",
    "cust omers",
    "1customers",
    "",
    "a" * 64,
    "customers)",
    "custómers",
]


@pytest.mark.parametrize("bad", BAD_IDENTIFIERS)
@pytest.mark.parametrize(
    "path",
    [
        ("schema",),
        ("customers", "table"),
        ("customers", "email"),
        ("orders", "total"),
        ("refunds", "amount"),
    ],
)
def test_a_mapping_with_an_unsafe_identifier_is_rejected_before_any_query(
    loaded: None, path: tuple[str, ...], bad: str
) -> None:
    with pytest.raises(ValueError):
        opened = open_connector(config(mapping=with_change(path, bad)))
        try:
            opened.customer_count()
        finally:
            opened.close()
    with psycopg.connect(admin_dsn()) as db:
        n = db.execute("select count(*) from retail.orders").fetchone()
    assert n == (len(WORLD.orders),)


@pytest.mark.parametrize(
    "path",
    [("customers", "table"), ("customers", "email"), ("orders", "total"), ("schema",)],
)
def test_a_mapping_naming_something_that_does_not_exist_is_rejected(
    loaded: None, path: tuple[str, ...]
) -> None:
    with pytest.raises(ValueError):
        opened = open_connector(config(mapping=with_change(path, "not_in_the_database")))
        try:
            opened.customer_count()
        finally:
            opened.close()


def test_a_valid_mapping_with_the_same_shape_still_works(loaded: None) -> None:
    opened = open_connector(config(mapping=with_change(("customers", "table"), "customers")))
    try:
        assert opened.customer_count() == len(WORLD.customers)
    finally:
        opened.close()


def test_only_postgres_is_supported() -> None:
    for kind in ("csv", "mysql", "rest"):
        with pytest.raises(ValueError):
            open_connector(
                SourceConfig(type=kind, secret_ref=DEMO_SECRET_REF, mapping=DEMO_MAPPING)
            )


# ---- nothing from the customer is logged -------------------------------------------------


def test_no_customer_data_reaches_the_logs(
    connector: CustomerConnector, caplog: pytest.LogCaptureFixture
) -> None:
    customer, order, refund = a_customer_with_a_refund()
    caplog.set_level(logging.DEBUG)
    connector.find_by_email(customer.email)
    connector.find_by_phone(customer.phone)
    connector.find_by_order(order.order_id)
    connector.orders_for(customer.key)
    connector.refunds_for_order(order.order_id)
    connector.customer_count()
    connector.prove_read_only()
    connector.find_by_email("x' or '1'='1")
    text_logged = caplog.text
    digits = re.sub(r"\D", "", customer.phone)
    for secret in (customer.name, customer.email, customer.phone, digits, str(refund.amount)):
        assert secret not in text_logged
    assert "password" not in text_logged.lower()


def test_a_failed_proof_logs_no_connection_string(
    throwaway_roles: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    stored = Path(get_settings().secrets_dir) / throwaway_roles["writer"].removeprefix("file:")
    value = stored.read_text(encoding="utf-8").strip()
    password = re.search(r"password=(\S+)", value)
    opened = open_connector(config(secret_ref=throwaway_roles["writer"]))
    try:
        with pytest.raises(ReadOnlyViolation) as caught:
            opened.prove_read_only()
    finally:
        opened.close()
    assert password is not None
    assert password.group(1) not in caplog.text
    assert password.group(1) not in str(caught.value)
