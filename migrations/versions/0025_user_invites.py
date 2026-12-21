"""Invite link columns on users (ADR-0033).

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-21
"""

from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Only the sha256 of the token is stored. RLS on `users` already covers the new columns.
    op.execute(
        """
        alter table users
          add column invite_token_hash text,
          add column invite_expires_at timestamptz
        """
    )
    op.execute(
        "create unique index users_invite_token_key on users (invite_token_hash)"
        " where invite_token_hash is not null"
    )


def downgrade() -> None:
    op.execute("drop index if exists users_invite_token_key")
    op.execute("alter table users drop column invite_expires_at, drop column invite_token_hash")
