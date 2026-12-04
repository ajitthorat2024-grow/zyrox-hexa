"""Apply every migration, undo them all, and apply them again: `make migrate-roundtrip`.

This runs on a throwaway database that it creates and always drops, never on your real local
database: undoing migrations deletes data (see zyrox.common.migrations). It needs the local
bootstrap superuser from docker-compose.yml (POSTGRES_ADMIN_PASSWORD, default `postgres`).
"""

import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from psycopg.conninfo import make_conninfo
from sqlalchemy.engine import URL, make_url

from zyrox.common.config import get_settings


def _admin_conninfo(url: URL, database: str) -> str:
    return make_conninfo(
        host=url.host or "127.0.0.1",
        port=url.port or 5432,
        user="postgres",
        password=os.environ.get("POSTGRES_ADMIN_PASSWORD", "postgres"),
        dbname=database,
    )


@contextmanager
def throwaway_database(prefix: str = "roundtrip") -> Iterator[URL]:
    """A new empty database set up like the real one; dropped when the block ends."""
    settings = get_settings()
    if settings.environment != "local":
        raise RuntimeError("Refusing: this only works against a local database.")
    owner = make_url(settings.migration_database_url.get_secret_value())
    name = f"{prefix}_{uuid4().hex[:10]}"
    ident = sql.Identifier(name)
    with psycopg.connect(_admin_conninfo(owner, "postgres"), autocommit=True) as admin:
        admin.execute(sql.SQL("create database {}").format(ident))
    try:
        # The same grants as infra/local/postgres-init.sql gives the real database (the roles
        # themselves already exist for the whole server).
        with psycopg.connect(_admin_conninfo(owner, name), autocommit=True) as db:
            db.execute("create extension if not exists vector")
            db.execute(
                sql.SQL("grant connect on database {} to owner, app").format(ident),
            )
            db.execute("grant usage, create on schema public to owner")
            db.execute("grant usage on schema public to app")
            db.execute(
                "alter default privileges for role owner in schema public"
                " grant select, insert, update, delete on tables to app"
            )
            db.execute(
                "alter default privileges for role owner in schema public"
                " grant usage, select on sequences to app"
            )
        yield owner.set(database=name)
    finally:
        with psycopg.connect(_admin_conninfo(owner, "postgres"), autocommit=True) as admin:
            admin.execute(sql.SQL("drop database if exists {} with (force)").format(ident))


def run_migrations(url: URL, steps: tuple[str, ...]) -> None:
    """Run alembic against `url` ("up" applies everything, "down" undoes everything)."""
    previous = os.environ.get("MIGRATION_DATABASE_URL")
    os.environ["MIGRATION_DATABASE_URL"] = url.render_as_string(hide_password=False)
    get_settings.cache_clear()
    try:
        root = Path(__file__).resolve().parents[1]
        config = Config(str(root / "alembic.ini"))
        config.set_main_option("script_location", str(root / "migrations"))
        for step in steps:
            if step == "up":
                command.upgrade(config, "head")
            else:
                command.downgrade(config, "base")
    finally:
        if previous is None:
            os.environ.pop("MIGRATION_DATABASE_URL", None)
        else:
            os.environ["MIGRATION_DATABASE_URL"] = previous
        get_settings.cache_clear()


def main() -> int:
    with throwaway_database() as url:
        print(f"Round trip on a throwaway database ({url.database}); your real one is untouched.")
        run_migrations(url, ("up", "down", "up"))
        # The app role must still be able to reach the tables the migrations made.
        app = url.set(username="app", password="app")  # noqa: S106 (local development role)
        with psycopg.connect(
            app.render_as_string(hide_password=False).replace("+psycopg", "")
        ) as c:
            c.execute("select count(*) from tenants").fetchone()
    print("Migrations apply, undo and apply again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
