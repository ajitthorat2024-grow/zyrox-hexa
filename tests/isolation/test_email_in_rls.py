"""ADR-0004 tables on the real database: isolation between tenants, and the queue functions."""

from collections.abc import Iterator
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from zyrox.common.db import tenant_session

TABLES = (
    "channel_accounts",
    "sync_cursors",
    "inbound_messages",
    "jobs",
    "spam_verdicts",
    "sender_blocklist",
)


@dataclass(frozen=True)
class Mail:
    a: UUID
    b: UUID
    kind: str


@pytest.fixture
def mail(owner_engine: Engine) -> Iterator[Mail]:
    """Two tenants, each with one row in every email-in table."""
    ids = {name: uuid4() for name in ("a", "b")}
    kind = f"test-{uuid4().hex[:8]}"
    with owner_engine.begin() as c:
        for name, tenant in ids.items():
            account, message, user = uuid4(), uuid4(), uuid4()
            c.execute(
                text("insert into tenants (id, name) values (:t, :n)"), {"t": tenant, "n": name}
            )
            c.execute(
                text(
                    "insert into users (id, tenant_id, email, name, role)"
                    " values (:u, :t, :e, 'U', 'admin')"
                ),
                {"u": user, "t": tenant, "e": f"{name}-{uuid4().hex[:8]}@example.test"},
            )
            c.execute(
                text(
                    "insert into channel_accounts (id, tenant_id, type, address)"
                    " values (:a, :t, 'rest', :addr)"
                ),
                {"a": account, "t": tenant, "addr": f"{name}@example.test"},
            )
            c.execute(
                text("insert into sync_cursors (channel_account_id, tenant_id) values (:a, :t)"),
                {"a": account, "t": tenant},
            )
            c.execute(
                text(
                    "insert into inbound_messages (id, tenant_id, channel_account_id, external_id,"
                    " from_addr, received_at, raw_ref, sha256, size_bytes, trace_id)"
                    " values (:m, :t, :a, 'x1', 's@example.test', now(), 'raw/x', 'abc', 1, 'tr')"
                ),
                {"m": message, "t": tenant, "a": account},
            )
            c.execute(
                text("insert into jobs (tenant_id, kind, payload) values (:t, :k, '{}'::jsonb)"),
                {"t": tenant, "k": kind},
            )
            c.execute(
                text(
                    "insert into spam_verdicts (tenant_id, inbound_message_id, verdict, reason)"
                    " values (:t, :m, 'spam', 'spam')"
                ),
                {"t": tenant, "m": message},
            )
            c.execute(
                text(
                    "insert into sender_blocklist (tenant_id, pattern, created_by)"
                    " values (:t, '@bad.example', :u)"
                ),
                {"t": tenant, "u": user},
            )
    yield Mail(ids["a"], ids["b"], kind)
    with owner_engine.begin() as c:
        for tenant in ids.values():
            for table in (*reversed(TABLES), "channel_accounts", "users"):
                c.execute(
                    text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                    {"t": tenant},
                )
            c.execute(text("delete from tenants where id = :t"), {"t": tenant})


def count(engine: Engine, tenant: UUID, sql: str) -> int:
    with tenant_session(engine, tenant) as session:
        return int(session.execute(text(sql)).scalar_one())


@pytest.mark.parametrize("table", TABLES)
def test_a_tenant_sees_only_its_own_rows(app_engine: Engine, mail: Mail, table: str) -> None:
    assert count(app_engine, mail.a, f"select count(*) from {table}") >= 1  # noqa: S608
    other = f"select count(*) from {table} where tenant_id = '{mail.b}'"  # noqa: S608
    assert count(app_engine, mail.a, other) == 0


@pytest.mark.parametrize("table", TABLES)
def test_no_tenant_set_means_no_rows(app_engine: Engine, mail: Mail, table: str) -> None:
    with app_engine.connect() as connection:
        assert connection.execute(text(f"select count(*) from {table}")).scalar_one() == 0  # noqa: S608


def test_a_tenant_cannot_queue_a_job_for_another_tenant(app_engine: Engine, mail: Mail) -> None:
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(app_engine, mail.a) as s,
    ):
        s.execute(
            text("insert into jobs (tenant_id, kind) values (:t, 'preprocess')"), {"t": mail.b}
        )


def test_a_claimed_job_is_never_given_out_twice(app_engine: Engine, mail: Mail) -> None:
    with app_engine.begin() as c:
        first = c.execute(text("select id, tenant_id from jobs_claim(:k, 10)"), {"k": mail.kind})
        claimed = {(row.id, row.tenant_id) for row in first}
        again = c.execute(text("select id from jobs_claim(:k, 10)"), {"k": mail.kind}).all()
    assert {tenant for _, tenant in claimed} == {mail.a, mail.b}  # the worker sees every tenant
    assert again == []  # but each job only once


def test_a_stuck_job_goes_back_to_pending_and_then_dies(
    app_engine: Engine, owner_engine: Engine, mail: Mail
) -> None:
    with app_engine.begin() as c:
        c.execute(text("select id from jobs_claim(:k, 10)"), {"k": mail.kind}).all()
    with owner_engine.begin() as c:
        c.execute(
            text(
                "update jobs set locked_at = now() - interval '1 hour', attempts = 1"
                " where kind = :k and tenant_id = :t"
            ),
            {"k": mail.kind, "t": mail.a},
        )
        c.execute(
            text(
                "update jobs set locked_at = now() - interval '1 hour', attempts = max_attempts"
                " where kind = :k and tenant_id = :t"
            ),
            {"k": mail.kind, "t": mail.b},
        )
    with app_engine.begin() as c:
        c.execute(text("select jobs_reap(interval '10 minutes')")).scalar_one()
    with owner_engine.connect() as c:
        rows: dict[UUID, str] = dict(
            c.execute(
                text("select tenant_id, status from jobs where kind = :k"), {"k": mail.kind}
            ).all()
        )
    assert rows == {mail.a: "pending", mail.b: "dead"}


def test_the_same_job_cannot_be_queued_twice_while_waiting(app_engine: Engine, mail: Mail) -> None:
    sql = text("insert into jobs (tenant_id, kind, dedupe_key) values (:t, 'preprocess', 'm-1')")
    with tenant_session(app_engine, mail.a) as s:
        s.execute(sql, {"t": mail.a})
    with pytest.raises(IntegrityError), tenant_session(app_engine, mail.a) as s:
        s.execute(sql, {"t": mail.a})
