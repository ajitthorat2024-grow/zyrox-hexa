"""llm_calls: how many personal items were hidden before the model read the text (ADR-0024).

Counts only, never values. Old rows read as 0 and {}. Same table, same row-level security, removed
by the same 90-day purge.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-14
"""

from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute(
        "alter table llm_calls"
        " add column pii_redacted int not null default 0 check (pii_redacted >= 0),"
        " add column pii_by_class jsonb not null default '{}'"
    )


def downgrade() -> None:
    op.execute("alter table llm_calls drop column pii_by_class, drop column pii_redacted")
