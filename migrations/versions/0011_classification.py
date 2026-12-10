"""Classification: each tenant's topics and the classifier's decision for each message.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-10
"""

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute(
        """
        create table topics (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          name text not null check (length(name) between 1 and 60),
          description text not null default '',
          active boolean not null default true,
          created_at timestamptz not null default now(),
          unique (tenant_id, name)
        )
        """
    )
    op.execute(
        """
        create table classifications (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          inbound_message_id uuid not null unique references inbound_messages(id)
            on delete cascade,
          topic text not null,
          intent text not null,
          entities jsonb not null default '[]'::jsonb,
          confidence numeric(4, 3) not null check (confidence between 0 and 1),
          method text not null check (method in ('rule', 'ml', 'llm')),
          needs_person boolean not null default false,
          reason text not null default '',
          flags jsonb not null default '[]'::jsonb,
          model text,
          prompt_version int,
          created_at timestamptz not null default now()
        )
        """
    )
    op.execute("create index classifications_topic_idx on classifications (tenant_id, topic)")
    # One fixed statement: the loop runs inside Postgres, no string building in Python.
    op.execute(
        """
        do $$
        declare t text;
        begin
          foreach t in array array['topics', 'classifications'] loop
            execute format('alter table %I enable row level security', t);
            execute format(
              'create policy tenant_isolation on %I'
              || ' using (tenant_id = nullif(current_setting(%L, true), %L)::uuid)'
              || ' with check (tenant_id = nullif(current_setting(%L, true), %L)::uuid)',
              t, 'app.tenant_id', '', 'app.tenant_id', '');
          end loop;
        end $$
        """
    )


def downgrade() -> None:
    op.execute("drop table if exists classifications")
    op.execute("drop table if exists topics")
