"""The migration round trip never touches the real database, and undoing is refused there.

Both run on throwaway databases, so a bug here cannot cost anyone their local data.
"""

import os
from collections.abc import Callable, Iterator

import psycopg
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from scripts.migrate_roundtrip import _admin_conninfo, run_migrations, throwaway_database
from tests.integration.helpers import Person
from zyrox.common.config import get_settings


@pytest.fixture
def real_database_has_data(
    make_person: Callable[..., Person], owner_engine: Engine
) -> Iterator[Person]:
    yield make_person()


def database_exists(name: str) -> bool:
    server = make_url(get_settings().migration_database_url.get_secret_value())
    with psycopg.connect(_admin_conninfo(server, "postgres")) as c:
        row = c.execute("select 1 from pg_database where datname = %s", (name,)).fetchone()
    return row is not None


def count_rows(engine: Engine) -> tuple[int, int]:
    with engine.connect() as c:
        tenants = c.execute(text("select count(*) from tenants")).scalar_one()
        users = c.execute(text("select count(*) from users")).scalar_one()
    return int(tenants), int(users)


def test_a_round_trip_leaves_the_real_database_alone_and_cleans_up(
    owner_engine: Engine, real_database_has_data: Person
) -> None:
    before = count_rows(owner_engine)
    assert before[0] >= 1
    try:
        with throwaway_database() as url:
            name = str(url.database)
            assert name != owner_engine.url.database
            run_migrations(url, ("up", "down", "up"))
    except psycopg.OperationalError as error:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip(f"no superuser access to the local server: {type(error).__name__}")
    assert count_rows(owner_engine) == before  # the incident, as a test
    assert not database_exists(name)  # and the throwaway database is gone


def test_undoing_is_refused_on_a_database_that_is_not_throwaway(
    monkeypatch: pytest.MonkeyPatch, owner_engine: Engine
) -> None:
    monkeypatch.delenv("ALLOW_DOWNGRADE", raising=False)
    try:
        ctx = throwaway_database(prefix="notallowed")
        url = ctx.__enter__()
    except psycopg.OperationalError as error:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip(f"no superuser access to the local server: {type(error).__name__}")
    try:
        run_migrations(url, ("up",))
        with pytest.raises(RuntimeError, match="Refusing to undo migrations"):
            run_migrations(url, ("down",))
        conninfo = url.set(drivername="postgresql").render_as_string(hide_password=False)
        with psycopg.connect(conninfo) as c:  # nothing was undone
            assert c.execute("select count(*) from tenants").fetchone() == (0,)
            assert c.execute("select version_num from alembic_version").fetchone() is not None
        monkeypatch.setenv("ALLOW_DOWNGRADE", "1")  # on purpose, it works
        run_migrations(url, ("down",))
        with psycopg.connect(conninfo) as c:
            assert c.execute("select to_regclass('public.tenants')").fetchone() == (None,)
    finally:
        ctx.__exit__(None, None, None)
