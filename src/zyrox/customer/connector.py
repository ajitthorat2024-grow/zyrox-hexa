"""Read-only access to a client's customer records (ADR-0023, Developer Guide 9.8).

The platform only ever reads from the client's database. The connection is opened read-only with a
statement timeout and a connect timeout, every value is a bind parameter, and every table and column
name comes from a mapping that is checked first (a plain-name pattern, then a look in
`information_schema`) and then quoted with `psycopg.sql.Identifier`. `prove_read_only` checks the
role's rights without trying to change anything. What comes back lives in memory only; nothing here
logs or stores a customer value or the connection string.
"""

import re
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Protocol

import psycopg
from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from zyrox.common.secrets import resolve

CONNECT_TIMEOUT_S = 5
STATEMENT_TIMEOUT_MS = 3000
MAX_ROWS = 5
MIN_PHONE_DIGITS = 10
SERVER_OPTIONS = (
    f"-c default_transaction_read_only=on -c statement_timeout={STATEMENT_TIMEOUT_MS}"
    " -c idle_in_transaction_session_timeout=10000"
)

Name = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")]


class ReadOnlyViolation(Exception):
    """The connecting role could change the client's system, so it must not be used."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CustomersMap(_Strict):
    table: Name
    key: Name
    email: Name
    phone: Name
    name: Name


class OrdersMap(_Strict):
    table: Name
    key: Name
    customer: Name
    status: Name
    total: Name
    currency: Name


class RefundsMap(_Strict):
    table: Name
    key: Name
    order: Name
    amount: Name
    currency: Name
    status: Name
    requested_at: Name
    expected_by: Name


class Mapping(_Strict):
    schema_name: Name = Field(alias="schema")
    customers: CustomersMap
    orders: OrdersMap
    refunds: RefundsMap

    def used(self) -> dict[str, set[str]]:
        """Table name to the set of columns the mapping reads from it."""
        out: dict[str, set[str]] = {}
        for part in (self.customers, self.orders, self.refunds):
            fields = part.model_dump()
            out.setdefault(fields.pop("table"), set()).update(fields.values())
        return out


class SourceConfig(BaseModel):
    type: str
    secret_ref: str
    mapping: dict[str, Any]


class CustomerRecord(BaseModel):
    ref: str
    name: str
    email: str
    phone: str | None


class OrderRecord(BaseModel):
    order_id: str
    status: str
    total: Decimal
    currency: str


class RefundRecord(BaseModel):
    refund_id: str
    order_id: str
    amount: Decimal
    currency: str
    status: str
    requested_at: datetime
    expected_by: datetime | None


class CustomerConnector(Protocol):
    def find_by_email(self, email: str) -> list[CustomerRecord]: ...
    def find_by_phone(self, phone: str) -> list[CustomerRecord]: ...
    def find_by_order(self, order_id: str) -> tuple[CustomerRecord, OrderRecord] | None: ...
    def orders_for(self, ref: str) -> list[OrderRecord]: ...
    def refunds_for_order(self, order_id: str) -> list[RefundRecord]: ...
    def customer_count(self) -> int: ...
    def prove_read_only(self) -> None: ...
    def close(self) -> None: ...


def open_connector(source: SourceConfig) -> CustomerConnector:
    """Check the mapping and return a connector. Nothing is sent to the client's system yet."""
    if source.type != "postgres":
        raise ValueError("unsupported customer source type")
    mapping = Mapping.model_validate(source.mapping)  # a ValidationError is a ValueError
    return PostgresConnector(source.secret_ref, mapping)


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


class PostgresConnector:
    def __init__(self, secret_ref: str, mapping: Mapping) -> None:
        self._secret_ref = secret_ref
        self._map = mapping
        self._conn: psycopg.Connection[tuple[Any, ...]] | None = None
        self._checked = False

    # ---- connection ---------------------------------------------------------------------

    def _connection(self) -> psycopg.Connection[tuple[Any, ...]]:
        if self._conn is None or self._conn.closed:
            self._checked = False
            self._conn = psycopg.connect(
                resolve(self._secret_ref),
                connect_timeout=CONNECT_TIMEOUT_S,
                options=SERVER_OPTIONS,
                autocommit=False,
            )
            self._conn.read_only = True
        return self._conn

    def close(self) -> None:
        if self._conn is not None and not self._conn.closed:
            self._conn.close()
        self._conn = None

    def _run(
        self, query: sql.Composed | str, params: tuple[Any, ...] = ()
    ) -> list[tuple[Any, ...]]:
        conn = self._connection()
        try:
            if not self._checked:
                self._check_names(conn)
            rows = conn.execute(query, params).fetchall()
        finally:
            conn.rollback()  # ends the read-only transaction; nothing was changed
        return rows

    def _check_names(self, conn: psycopg.Connection[tuple[Any, ...]]) -> None:
        """Every mapped schema, table and column must exist, as the connecting role sees it."""
        found = conn.execute(
            "select table_name, column_name from information_schema.columns"
            " where table_schema = %s",
            (self._map.schema_name,),
        ).fetchall()
        have: dict[str, set[str]] = {}
        for table, column in found:
            have.setdefault(table, set()).add(column)
        for table, columns in self._map.used().items():
            if not columns <= have.get(table, set()):
                raise ValueError("the mapping names a table or column that does not exist")
        self._checked = True

    # ---- building blocks ----------------------------------------------------------------

    def _t(self, table: str) -> sql.Composable:
        return sql.SQL("{}.{}").format(sql.Identifier(self._map.schema_name), sql.Identifier(table))

    def _customer_columns(self, alias: str) -> sql.Composable:
        c = self._map.customers
        return sql.SQL("{a}.{k}, {a}.{n}, {a}.{e}, {a}.{p}").format(
            a=sql.Identifier(alias),
            k=sql.Identifier(c.key),
            n=sql.Identifier(c.name),
            e=sql.Identifier(c.email),
            p=sql.Identifier(c.phone),
        )

    def _order_columns(self, alias: str) -> sql.Composable:
        o = self._map.orders
        return sql.SQL("{a}.{k}, {a}.{s}, {a}.{t}, {a}.{c}").format(
            a=sql.Identifier(alias),
            k=sql.Identifier(o.key),
            s=sql.Identifier(o.status),
            t=sql.Identifier(o.total),
            c=sql.Identifier(o.currency),
        )

    @staticmethod
    def _customer(row: tuple[Any, ...]) -> CustomerRecord:
        return CustomerRecord(
            ref=str(row[0]),
            name=str(row[1]),
            email=str(row[2]),
            phone=None if row[3] is None else str(row[3]),
        )

    @staticmethod
    def _order(row: tuple[Any, ...]) -> OrderRecord:
        return OrderRecord(
            order_id=str(row[0]), status=str(row[1]), total=row[2], currency=str(row[3]).strip()
        )

    # ---- lookups ------------------------------------------------------------------------

    def find_by_email(self, email: str) -> list[CustomerRecord]:
        c = self._map.customers
        query = sql.SQL(
            "select {cols} from {t} as c where lower(c.{e}) = lower(%s) limit {n}"
        ).format(
            cols=self._customer_columns("c"),
            t=self._t(c.table),
            e=sql.Identifier(c.email),
            n=sql.Literal(MAX_ROWS),
        )
        return [self._customer(r) for r in self._run(query, (email,))]

    def find_by_phone(self, phone: str) -> list[CustomerRecord]:
        digits = _digits(phone)
        if len(digits) < MIN_PHONE_DIGITS:
            return []
        c = self._map.customers
        query = sql.SQL(
            "select {cols} from {t} as c"
            " where right(regexp_replace(c.{p}, '[^0-9]', '', 'g'), 10) = %s limit {n}"
        ).format(
            cols=self._customer_columns("c"),
            t=self._t(c.table),
            p=sql.Identifier(c.phone),
            n=sql.Literal(MAX_ROWS),
        )
        return [self._customer(r) for r in self._run(query, (digits[-MIN_PHONE_DIGITS:],))]

    def find_by_order(self, order_id: str) -> tuple[CustomerRecord, OrderRecord] | None:
        c, o = self._map.customers, self._map.orders
        query = sql.SQL(
            "select {ccols}, {ocols} from {ot} as o join {ct} as c on c.{ck} = o.{oc}"
            " where o.{ok} = %s limit 1"
        ).format(
            ccols=self._customer_columns("c"),
            ocols=self._order_columns("o"),
            ot=self._t(o.table),
            ct=self._t(c.table),
            ck=sql.Identifier(c.key),
            oc=sql.Identifier(o.customer),
            ok=sql.Identifier(o.key),
        )
        rows = self._run(query, (order_id,))
        if not rows:
            return None
        return self._customer(rows[0][:4]), self._order(rows[0][4:])

    def orders_for(self, ref: str) -> list[OrderRecord]:
        o = self._map.orders
        query = sql.SQL("select {cols} from {t} as o where o.{oc} = %s limit {n}").format(
            cols=self._order_columns("o"),
            t=self._t(o.table),
            oc=sql.Identifier(o.customer),
            n=sql.Literal(MAX_ROWS),
        )
        return [self._order(r) for r in self._run(query, (ref,))]

    def refunds_for_order(self, order_id: str) -> list[RefundRecord]:
        r = self._map.refunds
        query = sql.SQL(
            "select r.{k}, r.{o}, r.{a}, r.{c}, r.{s}, r.{q}, r.{x} from {t} as r"
            " where r.{o} = %s limit {n}"
        ).format(
            k=sql.Identifier(r.key),
            o=sql.Identifier(r.order),
            a=sql.Identifier(r.amount),
            c=sql.Identifier(r.currency),
            s=sql.Identifier(r.status),
            q=sql.Identifier(r.requested_at),
            x=sql.Identifier(r.expected_by),
            t=self._t(r.table),
            n=sql.Literal(MAX_ROWS),
        )
        return [
            RefundRecord(
                refund_id=str(row[0]),
                order_id=str(row[1]),
                amount=row[2],
                currency=str(row[3]).strip(),
                status=str(row[4]),
                requested_at=row[5],
                expected_by=row[6],
            )
            for row in self._run(query, (order_id,))
        ]

    def customer_count(self) -> int:
        query = sql.SQL("select count(*) from {t}").format(t=self._t(self._map.customers.table))
        return int(self._run(query)[0][0])

    # ---- the proof ----------------------------------------------------------------------

    def prove_read_only(self) -> None:
        """Raise `ReadOnlyViolation` unless the role can only read the mapped tables.

        Only the role's rights are looked up; no change is ever attempted on the client's system.
        """
        role = self._run(
            "select rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls,"
            " case when exists (select 1 from pg_roles where rolname = 'pg_write_all_data')"
            " then pg_has_role(current_user, 'pg_write_all_data', 'USAGE') else false end"
            " from pg_roles where rolname = current_user"
        )
        if not role or any(role[0]):
            raise ReadOnlyViolation("the role has administrator or bulk-write rights")
        schema = self._map.schema_name
        if self._run("select has_schema_privilege(current_user, %s, 'CREATE')", (schema,))[0][0]:
            raise ReadOnlyViolation("the role may create objects in the customer schema")
        for table in self._map.used():
            can_write = self._run(
                "select has_table_privilege(current_user, format('%%I.%%I', %s::text, %s::text),"
                " 'INSERT,UPDATE,DELETE,TRUNCATE')"
                " or has_any_column_privilege(current_user, format('%%I.%%I', %s::text, %s::text),"
                " 'INSERT,UPDATE')",
                (schema, table, schema, table),
            )[0][0]
            if can_write:
                raise ReadOnlyViolation("the role may change a mapped table")
        if self._run("show transaction_read_only")[0][0] != "on":
            raise ReadOnlyViolation("the session is not read-only")
