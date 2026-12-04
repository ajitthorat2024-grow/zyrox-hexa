"""Alembic environment. Migrations run as the `owner` role, never as the app or a superuser."""

import os
from collections.abc import Collection, Mapping
from logging.config import fileConfig
from typing import Any

from alembic import context
from alembic.migration import MigrationContext
from alembic.runtime.migration import MigrationInfo
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url

from zyrox.common.config import get_settings
from zyrox.common.migrations import downgrade_allowed

if context.config.config_file_name is not None:
    # Keep the application's own loggers working when Alembic is run inside another process.
    fileConfig(context.config.config_file_name, disable_existing_loggers=False)

url = get_settings().migration_database_url.get_secret_value()
database = make_url(url).database


def refuse_unsafe_downgrade(
    ctx: MigrationContext, step: MigrationInfo, heads: Collection[Any], run_args: Mapping[str, Any]
) -> None:
    """Undoing a migration deletes data. Allow it only on a throwaway database (or on purpose).

    Called after each step, inside the transaction, so refusing here rolls the step back.
    """
    if not step.is_upgrade and not downgrade_allowed(database, os.environ):
        raise RuntimeError(
            f"Refusing to undo migrations on database {database!r}: that deletes its data. "
            "Use `make migrate-roundtrip` (a throwaway database), or set ALLOW_DOWNGRADE=1 if "
            "you really mean it."
        )


if context.is_offline_mode():
    context.configure(url=url, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, on_version_apply=refuse_unsafe_downgrade)
        with context.begin_transaction():
            context.run_migrations()
