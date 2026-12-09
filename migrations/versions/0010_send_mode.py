"""Per-mailbox send mode. Every mailbox starts, and stays, draft-only until someone turns it on.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-10
"""

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute(
        "alter table channel_accounts add column send_mode text not null default 'draft_only'"
        " check (send_mode in ('draft_only', 'live'))"
    )


def downgrade() -> None:
    op.execute("alter table channel_accounts drop column send_mode")
