"""Creating and dropping local databases for the migration round trip (psycopg only).

Every database name is quoted by psycopg as an identifier, never pasted into the statement.
Local development only: it connects as the bootstrap superuser from docker-compose.yml.
"""

import os

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo


def conninfo(host: str, port: int, database: str) -> str:
    return make_conninfo(
        host=host,
        port=port,
        user="postgres",
        password=os.environ.get("POSTGRES_ADMIN_PASSWORD", "postgres"),
        dbname=database,
    )


def create_database(host: str, port: int, name: str) -> None:
    """Create `name` and give the owner and app roles the same grants as the real database."""
    with psycopg.connect(conninfo(host, port, "postgres"), autocommit=True) as admin:
        admin.execute(sql.Composed([sql.SQL("create database "), sql.Identifier(name)]))
    with psycopg.connect(conninfo(host, port, name), autocommit=True) as db:
        # infra/local/postgres-init.sql does this for the real database (the roles already exist).
        db.execute("create extension if not exists vector")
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


def drop_database(host: str, port: int, name: str) -> None:
    with psycopg.connect(conninfo(host, port, "postgres"), autocommit=True) as admin:
        admin.execute(
            sql.Composed(
                [
                    sql.SQL("drop database if exists "),
                    sql.Identifier(name),
                    sql.SQL(" with (force)"),
                ]
            )
        )


def database_exists(host: str, port: int, name: str) -> bool:
    with psycopg.connect(conninfo(host, port, "postgres")) as admin:
        row = admin.execute("select 1 from pg_database where datname = %s", (name,)).fetchone()
    return row is not None
