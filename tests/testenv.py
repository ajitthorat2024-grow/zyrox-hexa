"""Local test runs use their own database, bucket and Valkey index (plan: iso-plan.md).

Pure functions, no database, no network. Messages carry names only, never URLs or passwords.
"""

from collections.abc import Mapping
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy.engine import make_url

DEV_DB_NAME = "platform"
TEST_DB_NAME = "platform_test"
TEST_BUCKET = "zyrox-test"
TEST_VALKEY_DB = 15
DEV_BUCKET = "zyrox-local"
TEST_BUCKET_PREFIXES = ("zyrox-test", "test-")


class TestTargetError(RuntimeError):
    """A test run was about to use the dev database, bucket or Valkey index."""

    __test__ = False  # not a test class, whatever pytest thinks of the name


def is_ci(environ: Mapping[str, str]) -> bool:
    return bool(environ.get("CI"))


def _test_database_url(raw: str) -> str:
    try:
        url = make_url(raw)
    except Exception:
        # Never echo the value: it holds a password.
        raise ValueError("a database URL setting is not a valid URL") from None
    name = url.database or DEV_DB_NAME
    if not name.endswith("_test"):
        name = f"{name}_test"
    return url.set(database=name).render_as_string(hide_password=False)


def _test_valkey_url(raw: str) -> str:
    parts = urlsplit(raw)
    return urlunsplit(parts._replace(path=f"/{TEST_VALKEY_DB}"))


def derive_test_env(environ: Mapping[str, str]) -> dict[str, str]:
    """Environment overrides that point a local test run at the test targets ({} in CI)."""
    if is_ci(environ):
        return {}
    from zyrox.common.config import get_settings  # lazy: settings must not be read before this

    settings = get_settings()
    app_url = environ.get("DATABASE_URL") or settings.database_url.get_secret_value()
    owner_url = (
        environ.get("MIGRATION_DATABASE_URL") or settings.migration_database_url.get_secret_value()
    )
    valkey = environ.get("VALKEY_URL") or settings.valkey_url
    return {
        "DATABASE_URL": _test_database_url(app_url),
        "MIGRATION_DATABASE_URL": _test_database_url(owner_url),
        "S3_BUCKET": TEST_BUCKET,
        "VALKEY_URL": _test_valkey_url(valkey),
    }


def assert_safe_target(database_name: str, bucket: str, valkey_db: int, *, ci: bool) -> None:
    """Refuse to run tests against the dev bucket, or (outside CI) the dev database or Valkey."""
    problems: list[str] = []
    # CI runs on disposable services whose defaults are the dev names, so the dev bucket is only
    # refused there when it is mixed with a test database (a half-redirected run).
    if bucket == DEV_BUCKET and (not ci or database_name.endswith("_test")):
        problems.append(f"bucket '{DEV_BUCKET}' is the dev bucket")
    if not ci:
        if not database_name.endswith("_test"):
            problems.append(f"database '{database_name}' must end in '_test'")
        if bucket != DEV_BUCKET and not bucket.startswith(TEST_BUCKET_PREFIXES):
            problems.append(f"bucket '{bucket}' must start with zyrox-test or test-")
        if valkey_db == 0:
            problems.append("Valkey index 0 is the dev index")
    if problems:
        raise TestTargetError("unsafe test target: " + "; ".join(problems))
