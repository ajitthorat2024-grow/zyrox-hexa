"""Alembic environment. Migrations run as the `owner` role, never as the app or a superuser."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from zyrox.common.config import get_settings

if context.config.config_file_name is not None:
    fileConfig(context.config.config_file_name)

url = get_settings().migration_database_url.get_secret_value()

if context.is_offline_mode():
    context.configure(url=url, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
