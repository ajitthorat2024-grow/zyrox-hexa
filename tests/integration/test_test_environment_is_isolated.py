"""Local test runs use their own database, bucket and Valkey index (iso-plan).

Under CI the stack is disposable and the redirect is off, so these tests skip there.
"""

import os
from uuid import uuid4

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests import testenv
from zyrox.common.config import get_settings
from zyrox.common.storage import ObjectStore

pytestmark = pytest.mark.skipif(
    bool(os.environ.get("CI")), reason="CI uses its own disposable services"
)


def test_the_session_is_connected_to_a_database_ending_in_test(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        name = connection.execute(text("select current_database()")).scalar_one()
    assert name.endswith("_test")


def test_the_app_and_migration_urls_both_name_the_test_database() -> None:
    settings = get_settings()
    assert make_url(settings.database_url.get_secret_value()).database == "platform_test"
    assert make_url(settings.migration_database_url.get_secret_value()).database == "platform_test"


def test_the_settings_do_not_point_at_the_dev_bucket_or_valkey_index() -> None:
    settings = get_settings()
    assert settings.s3_bucket != "zyrox-local"
    assert settings.s3_bucket == testenv.TEST_BUCKET
    assert settings.valkey_url.rstrip("/").endswith(f"/{testenv.TEST_VALKEY_DB}")


def test_the_store_fixture_never_uses_the_dev_bucket(store: ObjectStore) -> None:
    assert store.bucket != "zyrox-local"
    assert store.bucket.startswith(("test-", "zyrox-test"))


def test_a_job_inserted_by_a_test_is_not_visible_in_the_dev_database(
    owner_engine: Engine,
) -> None:
    tenant = uuid4()
    test_url = make_url(get_settings().migration_database_url.get_secret_value())
    dev_url = test_url.set(database=testenv.DEV_DB_NAME)
    with owner_engine.begin() as connection:
        connection.execute(
            text("insert into tenants (id, name) values (:t, 'Isolation Check')"), {"t": tenant}
        )
        connection.execute(
            text(
                "insert into jobs (tenant_id, kind, payload, dedupe_key)"
                " values (:t, 'classify', '{}'::jsonb, :k)"
            ),
            {"t": tenant, "k": f"iso-{tenant}"},
        )
    try:
        dev_engine = create_engine(dev_url, connect_args={"connect_timeout": 3})
        try:
            with dev_engine.connect() as connection:
                seen = connection.execute(
                    text("select count(*) from jobs where tenant_id = :t"), {"t": tenant}
                ).scalar_one()
        except Exception as error:
            pytest.skip(f"dev database not reachable: {type(error).__name__}")
        finally:
            dev_engine.dispose()
        assert seen == 0
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("delete from jobs where tenant_id = :t"), {"t": tenant})
            connection.execute(text("delete from tenants where id = :t"), {"t": tenant})
