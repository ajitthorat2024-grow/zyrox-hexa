"""SYN1d: migration 0019 (corrections.source) applies, undoes, applies again (throwaway DB)."""

import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import Engine
from sqlalchemy.engine import URL

from scripts.migrate_roundtrip import run_migrations, throwaway_database


def conninfo(url: URL) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def columns(url: URL) -> dict[str, tuple[str, str]]:
    with psycopg.connect(conninfo(url)) as c:
        rows = c.execute(
            "select column_name, is_nullable, coalesce(column_default, '') from"
            " information_schema.columns where table_name = 'corrections'"
        ).fetchall()
    return {name: (nullable, default) for name, nullable, default in rows}


def test_apply_undo_apply_works_and_the_new_shape_is_there(owner_engine: Engine) -> None:
    try:
        with throwaway_database(prefix="roundtrip") as url:
            run_migrations(url, ("up", "down", "up"))
            shape = columns(url)
            assert shape["source"][0] == "NO" and "human" in shape["source"][1]
            assert shape["user_id"][0] == "YES"
    except psycopg.OperationalError as error:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip(f"no superuser access to the local server: {type(error).__name__}")


def ops_stats_body(url: URL) -> str:
    with psycopg.connect(conninfo(url)) as c:
        row = c.execute("select pg_get_functiondef('ops_stats'::regproc)").fetchone()
    assert row is not None
    return " ".join(str(row[0]).lower().split())


def test_the_corrections_metric_counts_people_only_and_the_downgrade_restores_the_old_count(
    owner_engine: Engine,
) -> None:
    from alembic import command
    from alembic.config import Config

    from zyrox.common.config import get_settings

    try:
        ctx = throwaway_database(prefix="roundtrip")
        url = ctx.__enter__()
    except psycopg.OperationalError as error:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip(f"no superuser access to the local server: {type(error).__name__}")
    previous = os.environ.get("MIGRATION_DATABASE_URL")
    os.environ["MIGRATION_DATABASE_URL"] = url.render_as_string(hide_password=False)
    get_settings.cache_clear()
    try:
        root = Path(__file__).resolve().parents[2]
        config = Config(str(root / "alembic.ini"))
        config.set_main_option("script_location", str(root / "migrations"))
        command.upgrade(config, "head")
        assert "source = 'human'" in ops_stats_body(url)
        command.downgrade(config, "0018")
        old = ops_stats_body(url)
        assert "source" not in old
        assert "select count(*) from corrections where old_value <> new_value" in old
    finally:
        if previous is None:
            os.environ.pop("MIGRATION_DATABASE_URL", None)
        else:
            os.environ["MIGRATION_DATABASE_URL"] = previous
        get_settings.cache_clear()
        ctx.__exit__(None, None, None)


def test_the_rules_hold_on_a_freshly_migrated_database(owner_engine: Engine) -> None:
    try:
        ctx = throwaway_database(prefix="roundtrip")
        url = ctx.__enter__()
    except psycopg.OperationalError as error:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip(f"no superuser access to the local server: {type(error).__name__}")
    try:
        run_migrations(url, ("up",))
        tenant, account, first, second = uuid4(), uuid4(), uuid4(), uuid4()
        insert = (
            "insert into corrections (tenant_id, inbound_message_id, user_id, field, old_value,"
            " new_value, reason, source) values (%s, %s, null, 'topic', 'A', 'B', 'x', %s)"
        )
        with psycopg.connect(conninfo(url), autocommit=True) as c:
            c.execute("insert into tenants (id, name) values (%s, 'Test Co')", (tenant,))
            c.execute(
                "insert into channel_accounts (id, tenant_id, type, address, mailbox_type)"
                " values (%s, %s, 'rest', 'in@fast.test', 'company')",
                (account, tenant),
            )
            for message in (first, second):
                c.execute(
                    "insert into inbound_messages (id, tenant_id, channel_account_id, external_id,"
                    " from_addr, subject, received_at, raw_ref, sha256, size_bytes, trace_id,"
                    " state) values (%s, %s, %s, %s, 'sender@example.test', 'Invented subject',"
                    " now(), %s, %s, 1, 'tr', 'ready')",
                    (message, tenant, account, message.hex, f"raw/{message.hex}", message.hex),
                )
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute(insert, (tenant, first, "human"))
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute(insert, (tenant, first, "robot"))
            c.execute(insert, (tenant, first, "synthetic"))
            c.execute(insert, (tenant, second, "synthetic_eval"))
            policies = c.execute(
                "select count(*) from pg_policies where tablename = 'corrections'"
                " and policyname = 'tenant_isolation'"
            ).fetchone()
            forced = c.execute(
                "select relrowsecurity from pg_class where relname = 'corrections'"
            ).fetchone()
        assert policies == (1,)
        assert forced == (True,)
    finally:
        ctx.__exit__(None, None, None)
