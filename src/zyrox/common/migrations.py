"""Safety rule for undoing migrations.

`alembic downgrade` drops tables, and with them everything in them. It was once run on the local
development database and deleted the seeded admin, which only its owner can recreate. So an
undo is refused on any database that is not a throwaway one made by `make migrate-roundtrip`,
unless the person sets ALLOW_DOWNGRADE=1 on purpose.
"""

from collections.abc import Mapping

THROWAWAY_PREFIXES = ("roundtrip_", "guardtest_")


def downgrade_allowed(database: str | None, environ: Mapping[str, str]) -> bool:
    if environ.get("ALLOW_DOWNGRADE") == "1":
        return True
    return bool(database) and str(database).startswith(THROWAWAY_PREFIXES)
