"""Job de-duplication is per tenant (ADR-0004 addendum).

The first version of the index was on (kind, dedupe_key) alone, so one tenant queueing a job
could make another tenant's identical key silently do nothing. A tenant must never be able to
affect another tenant's queue, even by accident.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04
"""

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("drop index jobs_dedupe_key")
    op.execute(
        "create unique index jobs_dedupe_key on jobs (tenant_id, kind, dedupe_key)"
        " where dedupe_key is not null and status in ('pending', 'running')"
    )


def downgrade() -> None:
    op.execute("drop index jobs_dedupe_key")
    op.execute(
        "create unique index jobs_dedupe_key on jobs (kind, dedupe_key)"
        " where dedupe_key is not null and status in ('pending', 'running')"
    )
