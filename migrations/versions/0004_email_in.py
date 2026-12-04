"""Email in: channel accounts, bookmarks, messages, the job queue, spam (ADR-0004).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-04
"""

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute(
        """
        create table channel_accounts (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          type text not null check (type in ('gmail', 'smtp_imap', 'ses', 'rest')),
          address text not null,
          display_name text,
          secret_ref text,
          status text not null default 'pending'
            check (status in ('pending', 'connected', 'error', 'paused')),
          last_error text,
          created_at timestamptz not null default now(),
          updated_at timestamptz not null default now()
        )
        """
    )
    op.execute(
        "create unique index channel_accounts_address_key"
        " on channel_accounts (tenant_id, type, lower(address))"
    )

    op.execute(
        """
        create table sync_cursors (
          channel_account_id uuid primary key references channel_accounts(id) on delete cascade,
          tenant_id uuid not null references tenants(id),
          cursor_value text,
          watch_expires_at timestamptz,
          updated_at timestamptz not null default now()
        )
        """
    )

    op.execute(
        """
        create table inbound_messages (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          channel_account_id uuid not null references channel_accounts(id),
          external_id text not null,
          rfc822_message_id text,
          from_addr text not null,
          from_name text,
          subject text not null default '',
          received_at timestamptz not null,
          raw_ref text not null,
          sha256 text not null,
          size_bytes bigint not null,
          text_ref text,
          language text,
          thread_key text,
          has_attachments boolean not null default false,
          auth_results jsonb not null default '{}'::jsonb,
          state text not null default 'new'
            check (state in ('new', 'preprocessed', 'spam', 'quarantined', 'ready')),
          trace_id text not null,
          created_at timestamptz not null default now(),
          updated_at timestamptz not null default now(),
          unique (channel_account_id, external_id)
        )
        """
    )
    op.execute(
        "create index inbound_messages_inbox_idx on inbound_messages (tenant_id, received_at desc)"
    )
    op.execute(
        "create index inbound_messages_thread_idx on inbound_messages (tenant_id, thread_key)"
    )
    op.execute("create index inbound_messages_sha_idx on inbound_messages (tenant_id, sha256)")

    op.execute(
        """
        create table jobs (
          id bigint generated always as identity primary key,
          tenant_id uuid not null references tenants(id),
          kind text not null,
          payload jsonb not null default '{}'::jsonb,
          dedupe_key text,
          status text not null default 'pending'
            check (status in ('pending', 'running', 'done', 'dead')),
          priority int not null default 0,
          attempts int not null default 0,
          max_attempts int not null default 5,
          run_after timestamptz not null default now(),
          locked_at timestamptz,
          last_error text,
          created_at timestamptz not null default now(),
          finished_at timestamptz
        )
        """
    )
    op.execute(
        "create index jobs_claim_idx on jobs (kind, priority desc, run_after)"
        " where status = 'pending'"
    )
    op.execute(
        "create unique index jobs_dedupe_key on jobs (kind, dedupe_key)"
        " where dedupe_key is not null and status in ('pending', 'running')"
    )
    op.execute("create index jobs_tenant_idx on jobs (tenant_id, status)")

    op.execute(
        """
        create table spam_verdicts (
          id bigint generated always as identity primary key,
          tenant_id uuid not null references tenants(id),
          inbound_message_id uuid not null unique references inbound_messages(id)
            on delete cascade,
          verdict text not null check (verdict in ('spam', 'automated', 'suspect')),
          reason text not null
            check (reason in ('spam', 'phishing', 'virus', 'auto_reply', 'bounce', 'newsletter')),
          score numeric(6, 2),
          filters jsonb not null default '[]'::jsonb,
          released_by uuid references users(id),
          released_at timestamptz,
          created_at timestamptz not null default now()
        )
        """
    )
    op.execute("create index spam_verdicts_list_idx on spam_verdicts (tenant_id, created_at desc)")

    op.execute(
        """
        create table sender_blocklist (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          pattern text not null,
          created_by uuid not null references users(id),
          created_at timestamptz not null default now(),
          unique (tenant_id, pattern)
        )
        """
    )

    # One fixed statement, no string building in Python: the loop runs inside Postgres.
    op.execute(
        """
        do $$
        declare t text;
        begin
          foreach t in array array[
            'channel_accounts', 'sync_cursors', 'inbound_messages',
            'jobs', 'spam_verdicts', 'sender_blocklist'
          ] loop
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

    # The worker looks for the next job before any tenant is known. These two functions are the
    # only way across tenants: they run as the migration role and touch only the queue.
    op.execute(
        """
        create function jobs_claim(p_kind text, p_limit int)
        returns setof jobs
        language sql security definer set search_path = public, pg_temp
        as $$
          update jobs set status = 'running', attempts = attempts + 1, locked_at = now()
          where id in (
            select id from jobs
            where status = 'pending' and kind = p_kind and run_after <= now()
            order by priority desc, run_after
            for update skip locked
            limit least(greatest(p_limit, 1), 50)
          )
          returning *
        $$
        """
    )
    op.execute(
        """
        create function jobs_reap(p_timeout interval)
        returns int
        language sql security definer set search_path = public, pg_temp
        as $$
          with stuck as (
            update jobs
            set status = case when attempts >= max_attempts then 'dead' else 'pending' end,
                locked_at = null,
                last_error = 'worker stopped before finishing',
                finished_at = case when attempts >= max_attempts then now() end
            where status = 'running' and locked_at < now() - p_timeout
            returning 1
          )
          select count(*)::int from stuck
        $$
        """
    )
    op.execute("revoke all on function jobs_claim(text, int) from public")
    op.execute("grant execute on function jobs_claim(text, int) to app")
    op.execute("revoke all on function jobs_reap(interval) from public")
    op.execute("grant execute on function jobs_reap(interval) to app")


def downgrade() -> None:
    op.execute("drop function if exists jobs_reap(interval)")
    op.execute("drop function if exists jobs_claim(text, int)")
    op.execute("drop table if exists sender_blocklist cascade")
    op.execute("drop table if exists spam_verdicts cascade")
    op.execute("drop table if exists jobs cascade")
    op.execute("drop table if exists inbound_messages cascade")
    op.execute("drop table if exists sync_cursors cascade")
    op.execute("drop table if exists channel_accounts cascade")
