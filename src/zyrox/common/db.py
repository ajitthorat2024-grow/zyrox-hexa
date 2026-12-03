"""Database access. Every query for tenant data goes through `tenant_session`.

The session sets `app.tenant_id` for the current transaction only, so Row-Level Security shows
that tenant's rows and nothing else. Without it, tenant tables return no rows at all.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from zyrox.common.config import get_settings


def make_engine(url: str | None = None) -> Engine:
    """An engine for the app role. Migrations use their own owner-role engine in Alembic."""
    return create_engine(url or get_settings().database_url.get_secret_value(), pool_pre_ping=True)


@contextmanager
def tenant_session(engine: Engine, tenant_id: UUID) -> Iterator[Session]:
    """One transaction scoped to one tenant. Commits on success, rolls back on any error."""
    if not isinstance(tenant_id, UUID):
        raise TypeError("tenant_id must be a UUID")
    with Session(engine) as session, session.begin():
        # set_config(..., true) lasts until the transaction ends, and it takes a bound value.
        session.execute(
            text("select set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant_id)}
        )
        yield session
