"""PR 3a: migration 0025 (invite columns on `users`) applies, undoes and applies again.

Spec: plan-pr3-users-admin.md. Two nullable columns `invite_token_hash text` and
`invite_expires_at timestamptz`, and a unique index on the hash where it is not null. The
downgrade (to 0024) removes the columns and the index. Runs on a throwaway database.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine
from sqlalchemy.engine import URL

from scripts.migrate_roundtrip import run_migrations, throwaway_database
from zyrox.common.config import get_settings


def conninfo(url: URL) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def invite_columns(url: URL) -> dict[str, tuple[str, str]]:
    with psycopg.connect(conninfo(url)) as c:
        rows = c.execute(
            "select column_name, is_nullable, data_type from information_schema.columns"
            " where table_name = 'users' and column_name like 'invite_%'"
        ).fetchall()
    return {name: (nullable, kind) for name, nullable, kind in rows}


@contextmanager
def database() -> Iterator[URL]:
    try:
        ctx = throwaway_database(prefix="roundtrip")
        url = ctx.__enter__()
    except psycopg.OperationalError as error:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip(f"no superuser access to the local server: {type(error).__name__}")
    try:
        yield url
    finally:
        ctx.__exit__(None, None, None)


@contextmanager
def alembic_config(url: URL) -> Iterator[Config]:
    previous = os.environ.get("MIGRATION_DATABASE_URL")
    os.environ["MIGRATION_DATABASE_URL"] = url.render_as_string(hide_password=False)
    get_settings.cache_clear()
    try:
        root = Path(__file__).resolve().parents[2]
        config = Config(str(root / "alembic.ini"))
        config.set_main_option("script_location", str(root / "migrations"))
        yield config
    finally:
        if previous is None:
            os.environ.pop("MIGRATION_DATABASE_URL", None)
        else:
            os.environ["MIGRATION_DATABASE_URL"] = previous
        get_settings.cache_clear()


def test_apply_undo_apply_works_and_the_columns_come_and_go(owner_engine: Engine) -> None:
    with database() as url, alembic_config(url) as config:
        command.upgrade(config, "head")
        assert invite_columns(url) == {
            "invite_token_hash": ("YES", "text"),
            "invite_expires_at": ("YES", "timestamp with time zone"),
        }
        command.downgrade(config, "0024")
        assert invite_columns(url) == {}
        command.upgrade(config, "head")
        assert set(invite_columns(url)) == {"invite_token_hash", "invite_expires_at"}


def test_the_whole_chain_still_round_trips(owner_engine: Engine) -> None:
    with database() as url:
        run_migrations(url, ("up", "down", "up"))
        assert set(invite_columns(url)) == {"invite_token_hash", "invite_expires_at"}


def test_the_unique_index_rejects_a_repeated_hash_but_allows_many_nulls(
    owner_engine: Engine,
) -> None:
    with database() as url:
        run_migrations(url, ("up",))
        with psycopg.connect(conninfo(url), autocommit=True) as c:
            tenant = uuid4()
            c.execute("insert into tenants (id, name) values (%s, 'Test Co')", (tenant,))
            add = (
                "insert into users (tenant_id, email, name, role, invite_token_hash)"
                " values (%s, %s, 'Invented Person', 'agent', %s)"
            )
            c.execute(add, (tenant, "a@example.test", None))
            c.execute(add, (tenant, "b@example.test", None))  # many nulls are fine
            c.execute(add, (tenant, "c@example.test", "h" * 64))
            with pytest.raises(psycopg.errors.UniqueViolation):
                c.execute(add, (tenant, "d@example.test", "h" * 64))
