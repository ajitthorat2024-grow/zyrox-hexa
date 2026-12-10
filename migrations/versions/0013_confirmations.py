"""Corrections may confirm the AI's label (new value equal to the old one).

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-10
"""

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # The check was written inline, so Postgres named it; find it by what it says.
    op.execute(
        """
        do $$
        declare c text;
        begin
          for c in select conname from pg_constraint
                   where conrelid = 'corrections'::regclass and contype = 'c'
                     and pg_get_constraintdef(oid) like '%new_value <> old_value%'
          loop
            execute format('alter table corrections drop constraint %I', c);
          end loop;
        end $$
        """
    )


def downgrade() -> None:
    op.execute("delete from corrections where new_value = old_value")
    op.execute("alter table corrections add check (new_value <> old_value)")
