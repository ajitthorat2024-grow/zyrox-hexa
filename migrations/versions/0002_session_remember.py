"""Remember whether a session was started with "keep me signed in" (ADR-0003 addendum).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-03
"""

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("alter table user_sessions add column remember boolean not null default false")


def downgrade() -> None:
    op.execute("alter table user_sessions drop column remember")
