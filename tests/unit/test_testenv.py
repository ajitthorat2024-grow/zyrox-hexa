"""tests/testenv.py points local test runs at their own database, bucket and Valkey index.

Plan: .claude/reports/iso-plan.md. Pure functions, no database, no network.
"""

import pytest
from sqlalchemy.engine import make_url

from tests import testenv
from tests.testenv import TestTargetError, assert_safe_target, derive_test_env, is_ci

APP = "postgresql+psycopg://app:app-pass-123@db.example:5433/platform"
OWNER = "postgresql+psycopg://owner:owner-pass-456@db.example:5433/platform"
DEV_ENV = {
    "DATABASE_URL": APP,
    "MIGRATION_DATABASE_URL": OWNER,
    "S3_BUCKET": "zyrox-local",
    "VALKEY_URL": "redis://cache.example:6380/0",
}


def test_constants_match_the_plan() -> None:
    assert testenv.DEV_DB_NAME == "platform"
    assert testenv.TEST_DB_NAME == "platform_test"
    assert testenv.TEST_BUCKET == "zyrox-test"
    assert testenv.TEST_VALKEY_DB == 15


def test_only_the_database_name_changes_and_host_port_and_credentials_are_kept() -> None:
    derived = derive_test_env(DEV_ENV)
    for key, original in (("DATABASE_URL", APP), ("MIGRATION_DATABASE_URL", OWNER)):
        before, after = make_url(original), make_url(derived[key])
        assert after.database == "platform_test"
        assert after.drivername == before.drivername
        assert after.host == before.host
        assert after.port == before.port
        assert after.username == before.username
        assert after.password == before.password


def test_the_bucket_is_the_test_bucket() -> None:
    assert derive_test_env(DEV_ENV)["S3_BUCKET"] == "zyrox-test"


def test_valkey_uses_index_15_and_keeps_host_and_port() -> None:
    url = derive_test_env(DEV_ENV)["VALKEY_URL"]
    assert url.startswith("redis://cache.example:6380")
    assert url.rstrip("/").endswith("/15")


def test_a_valkey_url_without_an_index_gets_index_15() -> None:
    env = {**DEV_ENV, "VALKEY_URL": "redis://cache.example:6380"}
    assert derive_test_env(env)["VALKEY_URL"].endswith("/15")


def test_an_already_test_database_name_is_not_suffixed_twice() -> None:
    env = {**DEV_ENV, "DATABASE_URL": APP.replace("/platform", "/platform_test")}
    assert make_url(derive_test_env(env)["DATABASE_URL"]).database == "platform_test"


def test_deriving_twice_gives_the_same_result() -> None:
    first = derive_test_env(DEV_ENV)
    second = derive_test_env({**DEV_ENV, **first})
    assert second == first


def test_nothing_is_redirected_in_ci() -> None:
    assert derive_test_env({**DEV_ENV, "CI": "true"}) == {}
    assert derive_test_env({"CI": "true"}) == {}
    assert derive_test_env({"CI": "1"}) == {}


def test_is_ci_follows_the_ci_variable() -> None:
    assert is_ci({"CI": "true"})
    assert is_ci({"CI": "1"})
    assert not is_ci({})
    assert not is_ci({"CI": ""})


def test_the_no_database_urls_on_port_one_stay_unreachable() -> None:
    env = {
        "DATABASE_URL": "postgresql+psycopg://app:x@127.0.0.1:1/platform",
        "MIGRATION_DATABASE_URL": "postgresql+psycopg://owner:x@127.0.0.1:1/platform",
        "S3_BUCKET": "zyrox-local",
        "VALKEY_URL": "redis://127.0.0.1:6379/0",
    }
    derived = derive_test_env(env)
    for key in ("DATABASE_URL", "MIGRATION_DATABASE_URL"):
        assert make_url(derived[key]).port == 1
        assert make_url(derived[key]).host == "127.0.0.1"


def test_the_no_database_gate_urls_keep_port_one_when_derived_from_run_gates() -> None:
    from scripts import run_gates

    derived = derive_test_env(run_gates.NO_DB_ENV | {"S3_BUCKET": "zyrox-local"})
    assert make_url(derived["DATABASE_URL"]).port == 1
    assert make_url(derived["MIGRATION_DATABASE_URL"]).port == 1


# ---------- guards ----------


def test_the_safe_targets_pass() -> None:
    assert_safe_target("platform_test", "zyrox-test", 15, ci=False)
    assert_safe_target("platform_test", "test-ab12cd34ef56", 15, ci=False)


def test_the_guard_never_raises_in_ci() -> None:
    assert_safe_target("platform", "zyrox-local", 0, ci=True)


def test_a_database_not_ending_in_test_is_refused() -> None:
    with pytest.raises(TestTargetError):
        assert_safe_target("platform", "zyrox-test", 15, ci=False)


def test_a_database_that_only_contains_test_is_refused() -> None:
    with pytest.raises(TestTargetError):
        assert_safe_target("platform_test_backup", "zyrox-test", 15, ci=False)


@pytest.mark.parametrize("bucket", ["zyrox-local", "zyrox", "prod-mail", ""])
def test_a_bucket_not_starting_with_a_test_prefix_is_refused(bucket: str) -> None:
    with pytest.raises(TestTargetError):
        assert_safe_target("platform_test", bucket, 15, ci=False)


def test_the_dev_bucket_is_refused_even_in_ci() -> None:
    with pytest.raises(TestTargetError):
        assert_safe_target("platform_test", "zyrox-local", 15, ci=True)


def test_valkey_index_zero_is_refused() -> None:
    with pytest.raises(TestTargetError):
        assert_safe_target("platform_test", "zyrox-test", 0, ci=False)


def test_the_error_names_the_problem_but_carries_no_secret_or_url() -> None:
    with pytest.raises(TestTargetError) as caught:
        assert_safe_target("platform", "zyrox-local", 0, ci=False)
    message = str(caught.value)
    assert "platform" in message
    assert "zyrox-local" in message
    for secret in ("app-pass-123", "owner-pass-456", "postgresql", "://"):
        assert secret not in message


def test_deriving_never_puts_a_password_in_an_error() -> None:
    # A broken URL must fail without echoing the credentials in it.
    env = {**DEV_ENV, "DATABASE_URL": "not a url with app-pass-123"}
    try:
        derive_test_env(env)
    except Exception as error:
        assert "app-pass-123" not in str(error)
