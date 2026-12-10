"""Classifications: how many model runs the answer rests on (1, or 3 for a borderline email).

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-10
"""

from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("alter table classifications add column runs smallint check (runs between 1 and 3)")
    # Rows written before this change always used three runs.
    op.execute("update classifications set runs = 3 where agreement is not null")


def downgrade() -> None:
    op.execute("alter table classifications drop column runs")
