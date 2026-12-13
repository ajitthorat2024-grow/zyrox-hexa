"""Create and migrate the local test database (`platform_test`). Never touches `platform`.

    uv run python -m scripts.test_db

Local development only: it connects as the bootstrap superuser, like `migrate-roundtrip`.
"""

import os
import sys

from sqlalchemy.engine import make_url

from scripts import pg_admin
from scripts.migrate_roundtrip import run_migrations
from tests import testenv
from zyrox.common.config import get_settings


def main() -> int:
    if testenv.is_ci(os.environ):
        print("CI is set: nothing to do (CI uses its own database).")
        return 0
    os.environ.update(testenv.derive_test_env(os.environ))
    get_settings.cache_clear()
    url = make_url(get_settings().migration_database_url.get_secret_value())
    name = url.database or ""
    testenv.assert_safe_target(name, testenv.TEST_BUCKET, testenv.TEST_VALKEY_DB, ci=False)
    host, port = url.host or "127.0.0.1", url.port or 5432
    if not pg_admin.database_exists(host, port, name):
        pg_admin.create_database(host, port, name)
        print(f"Created database {name}.")
    run_migrations(url, ("up",))
    print(f"Database {name} is migrated to the newest version.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
