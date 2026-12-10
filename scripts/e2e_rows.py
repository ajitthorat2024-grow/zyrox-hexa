"""Print how many corrections the browser tests' tenant has, as `field=value` pairs. Local only.

The real e2e test labels a message through the UI and then asks the database whether the row is
there. Labels and counts only: no mail text.
"""

import sys

from sqlalchemy import create_engine, text

from scripts.e2e_seed import TENANT
from zyrox.common.config import get_settings


def main() -> int:
    settings = get_settings()
    if settings.environment != "local":
        print("Refusing: this reads the local test database only.", file=sys.stderr)
        return 1
    engine = create_engine(settings.migration_database_url.get_secret_value())
    with engine.connect() as c:
        rows = c.execute(
            text(
                "select co.field, co.old_value, co.new_value from corrections co"
                " join tenants t on t.id = co.tenant_id where t.name = :n order by co.created_at"
            ),
            {"n": TENANT},
        ).all()
    print(f"corrections={len(rows)}")
    for r in rows:
        print(f"{r.field}:{r.old_value}->{r.new_value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
