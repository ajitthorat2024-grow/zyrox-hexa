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
from sqlalchemy.engine import URL, make_url

from scripts import pg_admin
from zyrox.common.config import get_settings


@contextmanager
def throwaway_database(prefix: str = "roundtrip") -> Iterator[URL]:
    """A new empty database set up like the real one; dropped when the block ends."""
    settings = get_settings()
    if settings.environment != "local":
        raise RuntimeError("Refusing: this only works against a local database.")
    owner = make_url(settings.migration_database_url.get_secret_value())
    host, port = owner.host or "127.0.0.1", owner.port or 5432
    name = f"{prefix}_{uuid4().hex[:10]}"
    pg_admin.create_database(host, port, name)
    try:
        yield owner.set(database=name)
    finally:
        pg_admin.drop_database(host, port, name)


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
